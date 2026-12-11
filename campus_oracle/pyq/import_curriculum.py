"""Load branch and term offerings from reviewed official PDF course tables."""

import argparse
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from campus_oracle.curriculum import parse_course_page
from campus_oracle.pyq import db
from campus_oracle.scrape_university import AITS_URL, BASE_URL, RAW, UniversitySite, download_pdf


def collect_courses(manifest: Path):
    sites = {}
    courses = {}
    for source in json.loads(manifest.read_text(encoding="utf-8")):
        url = source["url"]
        host = f"https://{urlsplit(url).netloc}/"
        if not url.startswith(host) or host not in {BASE_URL, AITS_URL}:
            raise ValueError(f"Unrecognized curriculum source: {url}")
        prefix = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
        pdf_path = next(iter(RAW.glob(f"{prefix}-*.pdf")), None)
        if pdf_path is None:
            if host not in sites:
                sites[host] = UniversitySite(host)
            pdf_path, _ = download_pdf(sites[host], url)
        pdf = PdfReader(pdf_path)
        regulation = source["regulation"]
        for table in source["tables"]:
            branch, number = table["branch"], table["page"]
            if branch not in db.AU_BRANCHES or type(number) is not int or not 1 <= number <= len(pdf.pages):
                raise ValueError(f"Invalid branch or PDF page for {url}.")
            rows = parse_course_page(pdf.pages[number - 1].extract_text(), semester=table.get("semester"),
                                     table_order=table.get("table_order", ()))
            if not rows:
                raise ValueError(f"No course table on {url} PDF page {number}.")
            for row in rows:
                term = table.get("move_codes", {}).get(row.code, row.semester)
                key = branch, regulation, term, row.code
                courses[key] = (*key, row.name, url, number)
    return courses


def import_curriculum(catalog: Path, manifest: Path):
    courses = collect_courses(manifest)
    if not courses:
        raise ValueError("The manifest contains no course tables.")
    db.migrate(catalog)
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM curriculum_courses")
        connection.executemany("""
            INSERT INTO curriculum_courses (branch, regulation, semester, code, name, source_url, source_page)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, courses.values())
    return len(courses), len({key[0] for key in courses})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("docs/curriculum-sources.json"))
    parser.add_argument("--db", type=Path, default=os.getenv("CAMPUS_ORACLE_PYQ_DB") or "data/pyq/catalog.sqlite3")
    args = parser.parse_args()
    try:
        count, branches = import_curriculum(args.db, args.manifest)
    except (OSError, ValueError, KeyError, PyPdfError, sqlite3.Error) as error:
        parser.exit(1, f"Could not import the curriculum: {error}\n")
    print(f"Imported {count} course offerings across {branches} branches.")


if __name__ == "__main__":
    main()
