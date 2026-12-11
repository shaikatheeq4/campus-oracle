"""Extract the text of a PDF into a JSON file."""

import argparse
import json
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from pypdf import PdfReader
from pypdf.errors import PyPdfError


def official_url(value):
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"http", "https"}
            and url.hostname
            and url.username is None
            and not any(char.isspace() for char in value)
        ):
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use a public HTTP or HTTPS URL.")


def publication_date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use a valid publication date in YYYY-MM-DD format.")


def extract_pages(pdf_path, metadata=None):
    pages = []
    pages_without_text = []
    with pdf_path.open("rb") as pdf_file:
        reader = PdfReader(pdf_file)
        for page_number, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if not text.strip():
                pages_without_text.append(page_number)
                text = ""
            record = {
                "source_filename": pdf_path.name,
                "page_number": page_number,
                "text": text,
            }
            if metadata:
                record["metadata"] = metadata
            pages.append(record)
    return pages, pages_without_text


def write_json(output_path, value):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output_path.parent, delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(value, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        temporary_path.replace(output_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="path to the source PDF")
    parser.add_argument("--official-url", type=official_url)
    parser.add_argument("--regulation", help="regulation code, for example R24")
    parser.add_argument("--document-type", help="for example syllabus")
    parser.add_argument("--publication-date", type=publication_date, metavar="YYYY-MM-DD")
    args = parser.parse_args()
    pdf_path = args.pdf
    metadata = {
        name: value.strip()
        for name in ("official_url", "regulation", "document_type", "publication_date")
        if (value := getattr(args, name)) and value.strip()
    }

    try:
        pages, pages_without_text = extract_pages(pdf_path, metadata)
    except (OSError, PyPdfError) as error:
        parser.exit(1, f"Could not read {pdf_path}: {error}\n")

    output_path = Path("data/processed") / pdf_path.with_suffix(".json").name
    try:
        write_json(output_path, pages)
    except OSError as error:
        parser.exit(1, f"Could not write {output_path}: {error}\n")

    print(f"Saved {len(pages)} page(s) to {output_path.as_posix()}")
    if pages_without_text:
        page_numbers = ", ".join(map(str, pages_without_text))
        print(f"No extractable text on page(s): {page_numbers} (possibly scanned or blank).")
    else:
        print("Every page had extractable text.")


if __name__ == "__main__":
    main()
