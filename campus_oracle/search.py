"""Find up to three passages in an extracted PDF using TF-IDF."""

import argparse
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from textwrap import fill

PASSAGE_WORDS = 120
OVERLAP_WORDS = 25
TOP_K = 3
REGULATION_CODE = re.compile(r"\b(?:AU|R)[- ]?\d{2,4}\b", re.IGNORECASE)
POLICY_TERMS = re.compile(r"\b(?:attendance|condonation|detention|eligibility)\b", re.IGNORECASE)
COURSE_CODE = re.compile(r"\b\d{2}[a-z]{1,5}\d{2,4}[a-z]\b", re.IGNORECASE)
COMPARISON = re.compile(r"\b(?:compare|comparison|versus|vs|differences?)\b", re.IGNORECASE)
ACADEMIC_TOPICS = {
    "promotion": r"\b(?:promot\w*|credit detention)\b",
    "degree-credits": r"\b(?:credits?.{0,35}graduat\w*|graduat\w*.{0,35}credits?)\b",
    "ece-semester-four": r"\b(?:semester (?:4|iv)|(?:4|iv) semester)\b.*\bece\b|"
                         r"\bece\b.*\b(?:semester (?:4|iv)|(?:4|iv) semester)\b",
    "exam-fees": r"\b(?:regular|supplementary)\b.*\bfees?\b|\bfees?\b.*\b(?:regular|supplementary)\b",
    "revaluation": r"\b(?:revaluation|recounting)\b",
    "scholarships": r"\b(?:scholarships?|fee reimbursement)\b",
    "exam-pattern": r"\b(?:midterm|mid-term|internal exam\w*)\b.*\b(?:external|end[ -]semester)\b",
}
QUESTION_WORDS = set(
    "a an and are at be by can could did do does for from had has have how i in is it "
    "many me much my of on or should the their this to was were what when where "
    "which who why will with would you".split()
)
# Add related syllabus terms to the query while keeping the student's wording.
QUERY_ALIASES = {
    "credit load": "total credits",
    "audio": "sound",
    "file size": "compression",
}


@dataclass(frozen=True)
class Passage:
    source_filename: str
    page_number: int
    text: str


def split_page(page):
    # Word positions let us take a slice without losing the PDF's line breaks.
    words = list(re.finditer(r"\S+", page["text"]))
    for start in range(0, len(words), PASSAGE_WORDS - OVERLAP_WORDS):
        end = min(start + PASSAGE_WORDS, len(words))
        yield Passage(
            page["source_filename"],
            page["page_number"],
            page["text"][words[start].start():words[end - 1].end()],
        )
        if end == len(words):
            break


def term_counts(text):
    terms = re.findall(r"[^\W_]+", text.casefold())
    return Counter(term for term in terms if term not in QUESTION_WORDS)


def query_term_counts(question):
    # Join tokens so spaces and hyphens between words are treated alike.
    normalized_question = " ".join(re.findall(r"[^\W_]+", question.casefold()))
    counts = term_counts(normalized_question)
    for phrase, expansion in QUERY_ALIASES.items():
        if re.search(rf"\b{re.escape(phrase)}\b", normalized_question):
            # Counter union adds new terms without counting an existing term twice.
            counts |= term_counts(expansion)
    return counts


class SearchIndex:
    def __init__(self, pages):
        self.pages = pages
        self.page_metadata = {
            (page["source_filename"], page["page_number"]): page.get("metadata", {}) for page in pages
        }
        self.source_formats = {
            page["source_filename"]: page.get("metadata", {}).get("source_format", "pdf")
            for page in pages
        }
        self.source_pages = {
            (page["source_filename"], page["page_number"]) for page in pages
        }
        self.passages = [passage for page in pages for passage in split_page(page)]
        counts_by_passage = [term_counts(passage.text) for passage in self.passages]
        document_frequency = Counter()
        for counts in counts_by_passage:
            document_frequency.update(counts.keys())

        # Give more weight to words that appear in fewer passages.
        self.idf = {
            term: math.log((1 + len(self.passages)) / (1 + frequency)) + 1
            for term, frequency in document_frequency.items()
        }
        self.vectors = [self.vector(counts) for counts in counts_by_passage]

    def vector(self, counts):
        weights = {
            term: count * self.idf[term]
            for term, count in counts.items()
            if term in self.idf
        }
        length = math.hypot(*weights.values())
        return {term: weight / length for term, weight in weights.items()}

    def search(self, question):
        query = self.vector(query_term_counts(question))
        matches = []
        for passage, vector in zip(self.passages, self.vectors):
            # The vectors have unit length, so their dot product is cosine similarity.
            score = sum(weight * vector.get(term, 0) for term, weight in query.items())
            if score > 0:
                matches.append((score, passage))
        matches.sort(key=lambda match: match[0], reverse=True)
        return matches[:TOP_K]


def load_pages(path):
    pages = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(pages, list):
        raise ValueError("Extracted JSON must be a list of pages.")
    for page in pages:
        if (
            not isinstance(page, dict)
            or not isinstance(page.get("source_filename"), str)
            or type(page.get("page_number")) is not int
            or page["page_number"] < 1
            or not isinstance(page.get("text"), str)
            or not isinstance(page.get("metadata", {}), dict)
        ):
            raise ValueError("Each page needs a source filename, positive page number, and text.")
    return pages


def load_index(path, supplement=None):
    pages = load_pages(path)
    if supplement is not None:
        unique = {(page["source_filename"], page["page_number"]): page for page in pages}
        unique.update({
            (page["source_filename"], page["page_number"]): page for page in load_pages(supplement)
        })
        pages = list(unique.values())
    return SearchIndex(pages)


def regulation_key(value):
    normalized = re.sub(r"[-\s]+", "", value).casefold()
    return "au" + normalized[4:] if re.fullmatch(r"au20\d{2}", normalized) else normalized


def select_regulation(index, question, regulation=None):
    requested = {regulation_key(code) for code in REGULATION_CODE.findall(question)}
    if regulation:
        requested.add(regulation_key(regulation))
    if not requested:
        return index
    if len(requested) != 1 and (regulation or not COMPARISON.search(question)):
        return None

    def matches(page):
        code = page.get("metadata", {}).get("regulation")
        return isinstance(code, str) and regulation_key(code) in requested

    matching_pages = [page for page in index.pages if matches(page)]
    if {regulation_key(page["metadata"]["regulation"]) for page in matching_pages} != requested:
        return None
    if len(matching_pages) == len(index.pages):
        return index
    return SearchIndex(matching_pages)


def academic_passages(index, question):
    codes = {code.casefold() for code in COURSE_CODE.findall(question)}
    topics = {topic for topic, pattern in ACADEMIC_TOPICS.items() if re.search(pattern, question, re.I)}
    if not topics and not codes:
        return []
    selected = []
    for page in index.pages:
        metadata = page.get("metadata", {})
        text = page["text"]
        tags = set(metadata.get("evidence_topics", ()))
        is_course = codes and metadata.get("document_type") == "syllabus"
        if topics & tags or (is_course and codes & {code.casefold() for code in COURSE_CODE.findall(text)}):
            selected.append(page)
    if codes and re.search(r"\b(?:unit|textbooks?|reference books?)\b", question, re.I):
        sections = [page for page in selected if "course-detail" in page.get("metadata", {}).get("evidence_topics", ())]
        if sections:
            selected = sections
    return [Passage(page["source_filename"], page["page_number"], page["text"])
            for page in selected[:6] if page["text"].strip()]


def evidence_passages(index, question):
    ranked = [passage for _, passage in index.search(question)]
    academic = academic_passages(index, question)
    if academic:
        covered = {(page.source_filename, page.page_number) for page in academic}
        return academic + [page for page in ranked if (page.source_filename, page.page_number) not in covered][:2]
    policy_terms = {term.casefold() for term in POLICY_TERMS.findall(question)}
    if not policy_terms:
        return ranked

    regulations = {
        (page["source_filename"], page["page_number"]): page["text"]
        for page in index.pages
        if page.get("metadata", {}).get("document_type") == "academic-regulation"
    }
    for position, passage in enumerate(ranked):
        key = (passage.source_filename, passage.page_number)
        matched_terms = {term.casefold() for term in POLICY_TERMS.findall(passage.text)}
        if key in regulations and policy_terms & matched_terms:
            # An exception or condition can continue on the next PDF page.
            context = [
                Passage(passage.source_filename, number, regulations[(passage.source_filename, number)])
                for number in (passage.page_number, passage.page_number + 1)
                if regulations.get((passage.source_filename, number), "").strip()
            ]
            covered = {(page.source_filename, page.page_number) for page in context}
            before = [hit for hit in ranked[:position] if (hit.source_filename, hit.page_number) not in covered]
            after = [hit for hit in ranked[position + 1:] if (hit.source_filename, hit.page_number) not in covered]
            return before + context + after
    return ranked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extracted_json", type=Path, help="JSON produced by ingest")
    parser.add_argument("question", help="question to search for")
    args = parser.parse_args()
    if not args.question.strip():
        parser.error("Enter a question to search for.")

    try:
        index = load_index(args.extracted_json)
        matches = index.search(args.question)
    except (OSError, ValueError) as error:
        parser.error(f"Could not search {args.extracted_json}: {error}")

    if not matches:
        print("No passages matched your keywords.")
        return

    for rank, (score, passage) in enumerate(matches, start=1):
        location = (
            "Official webpage" if index.source_formats[passage.source_filename] == "web"
            else f"PDF page {passage.page_number}"
        )
        print(
            f"{rank}. {passage.source_filename} | {location}"
            f" | TF-IDF score {score:.3f}"
        )
        print(fill(" ".join(passage.text.split()), width=88))
        print()


if __name__ == "__main__":
    main()
