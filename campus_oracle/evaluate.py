"""Measure how often search finds an expected PDF page in its top three passages."""

import argparse
import json
from pathlib import Path

from campus_oracle.answer import ProviderError, answer_question, citation_matches
from campus_oracle.search import TOP_K, Passage, evidence_passages, load_index, select_regulation


def evaluate(index, evaluation):
    if not isinstance(evaluation, dict):
        raise ValueError("The evaluation must be a JSON object.")
    source = evaluation.get("source_filename")
    questions = evaluation.get("questions")
    if not isinstance(source, str) or not isinstance(questions, list) or not questions:
        raise ValueError("The evaluation needs a source filename and a nonempty question list.")
    available_sources = {filename for filename, _ in index.source_pages}
    if available_sources != {source}:
        raise ValueError(f"The extracted JSON must contain only pages from {source}.")

    for case in questions:
        if not isinstance(case, dict):
            raise ValueError("Each evaluation question must be an object.")
        question = case.get("question")
        expected = case.get("expected_pages")
        if not isinstance(question, str) or not question.strip() or not isinstance(expected, list):
            raise ValueError("Each case needs a nonempty question and an expected_pages list.")
        if any(type(page) is not int or (source, page) not in index.source_pages for page in expected):
            raise ValueError(f"Expected page outside {source} for question: {question}")

    hits = 0
    answerable = 0
    unsupported = 0
    unsupported_with_matches = 0
    for case in questions:
        question = case["question"]
        expected = case["expected_pages"]
        retrieved = [passage.page_number for _, passage in index.search(question)]
        if expected:
            answerable += 1
            hit = any(page in expected for page in retrieved)
            hits += int(hit)
            status = "HIT" if hit else "MISS"
            print(f"{status} {question}")
            print(f"     Expected PDF pages {expected}; retrieved {retrieved}")
        else:
            unsupported += 1
            unsupported_with_matches += int(bool(retrieved))
            print(f"UNANSWERABLE {question}")
            print(f"     Retrieved PDF pages {retrieved}")

    print()
    if answerable:
        print(f"Hit rate at {TOP_K}: {hits}/{answerable} answerable questions ({hits / answerable:.1%})")
    else:
        print(f"Hit rate at {TOP_K}: no answerable questions to score")
    print(f"Unanswerable questions with keyword matches: {unsupported_with_matches}/{unsupported}")


def evaluate_academic(index, cases, live=False):
    def no_provider(*_args):
        raise ValueError("Expected an answer from the source without a provider request.")

    failures = 0
    skipped = 0
    corpus = [Passage(p["source_filename"], p["page_number"], p["text"]) for p in index.pages]
    for case in cases:
        question, check = case["question"], case["check"]
        scoped = select_regulation(index, question)
        expected = {tuple(pair) for pair in case["evidence"]}
        if check == "abstain" and not live:
            skipped += 1
            print(f"SKIP {case['id']} (requires a live provider)")
            continue
        try:
            if check == "retrieval" and not live:
                evidence = evidence_passages(scoped, question) if scoped else []
            else:
                request = no_provider if check == "direct" else None
                claims = answer_question(scoped, question, request) if scoped else []
                evidence = [citation for claim in claims for citation in claim.citations]
                if not all(citation_matches(citation, corpus) for citation in evidence):
                    raise ValueError("An answer cited text outside its source page.")
            found = {(index.page_metadata[(item.source_filename, item.page_number)].get("title", item.source_filename),
                      item.page_number)
                     for item in evidence}
            if (check == "abstain" and found) or not expected <= found:
                raise ValueError(f"Expected {sorted(expected)}; found {sorted(found)}.")
        except (ValueError, ProviderError) as error:
            failures += 1
            print(f"FAIL {case['id']}: {error}")
        else:
            print(f"PASS {case['id']} ({'answer' if live and check == 'retrieval' else check})")
    print(f"{len(cases) - failures - skipped} passed, {failures} failed, {skipped} skipped.")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extracted_json", type=Path, help="JSON produced by ingest")
    parser.add_argument("evaluation_json", type=Path, help="questions and expected PDF pages")
    parser.add_argument("--supplement", type=Path, help="another page index to include")
    parser.add_argument("--live", action="store_true", help="run the model for academic answer and abstention checks")
    args = parser.parse_args()
    try:
        index = load_index(args.extracted_json, args.supplement)
        evaluation = json.loads(args.evaluation_json.read_text(encoding="utf-8"))
        if isinstance(evaluation, list):
            if evaluate_academic(index, evaluation, args.live):
                parser.exit(1)
        else:
            evaluate(index, evaluation)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(f"Could not run evaluation: {error}")


if __name__ == "__main__":
    main()
