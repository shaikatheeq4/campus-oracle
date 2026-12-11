"""Index selected pages from the reviewed official academic source list."""

import argparse
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from campus_oracle.ingest import write_json
from campus_oracle.pyq.ocr import extract_textless
from campus_oracle.scrape_university import AITS_URL, BASE_URL, UniversitySite, download_pdf

MANIFEST = Path("docs/academic-sources.json")
OUTPUT = Path("data/processed/annamacharya-academic-supplement.json")


def import_academic_sources(manifest: Path, output: Path):
    rows = []
    sites = {}
    for entry in json.loads(manifest.read_text(encoding="utf-8")):
        url = entry["official_url"]
        host = f"https://{urlsplit(url).netloc}/"
        if host not in {AITS_URL, BASE_URL}:
            raise ValueError(f"Not an official Annamacharya or AITS Rajampet source: {url}")
        if host not in sites:
            sites[host] = UniversitySite(host)
        pdf, digest = download_pdf(sites[host], url)
        reader = PdfReader(pdf)
        selected = {int(number): topics for number, topics in entry["pages"].items()}
        if not selected or min(selected) < 1 or max(selected) > len(reader.pages):
            raise ValueError(f"Invalid physical PDF page in {url}.")
        all_text = [""] * len(reader.pages)
        transcriptions = {int(number): text for number, text in entry.get("transcriptions", {}).items()}
        if not transcriptions.keys() <= selected.keys():
            raise ValueError(f"A reviewed transcription is outside the selected pages of {url}.")
        for number in selected:
            all_text[number - 1] = transcriptions.get(number) or reader.pages[number - 1].extract_text() or ""
        scanned = [number for number in selected if not all_text[number - 1].strip()]
        if scanned:
            all_text, _, errors = extract_textless(pdf, all_text, scanned)
            if errors:
                raise ValueError(f"OCR failed for {url}: {errors}")
        for number in sorted(selected):
            text = all_text[number - 1]
            if not text.strip():
                raise ValueError(f"No searchable text on PDF page {number} of {url}.")
            metadata = {key: value for key, value in entry.items() if key not in {"pages", "transcriptions"}}
            metadata.update(
                source_format="pdf", source_page_count=len(reader.pages), evidence_topics=selected[number],
                extracted_on=date.today().isoformat(), sha256=digest,
                text_method=("reviewed-transcription" if number in transcriptions else "ocr" if number in scanned else "pdf"),
            )
            rows.append({"source_filename": pdf.name, "page_number": number, "text": text, "metadata": metadata})
        print(f"Indexed {entry['title']}: PDF pages {', '.join(map(str, sorted(selected)))}")
    write_json(output, rows)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    try:
        count = import_academic_sources(args.manifest, args.output)
    except (OSError, ValueError, KeyError, PyPdfError) as error:
        parser.exit(1, f"Could not index the academic sources: {error}\n")
    print(f"Saved {count} academic pages.")


if __name__ == "__main__":
    main()
