"""Import a reviewed list of exam-paper links into the local catalog."""

import argparse
import os
import sqlite3
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from campus_oracle.pyq import db, uploads
from campus_oracle.pyq.models import FilterText, PaperReview, ReviewText


class ArchiveLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_name: ReviewText
    source_kind: Literal["official", "third_party"]
    source_page: int = Field(0, ge=0, le=10_000)
    subject_aliases: list[FilterText] = Field(default_factory=list, max_length=16)
    paper: PaperReview


def import_links(catalog: Path, manifest: Path) -> dict[str, int]:
    records = TypeAdapter(list[ArchiveLink]).validate_json(manifest.read_bytes())
    db.migrate(catalog)
    added = 0
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        for record in records:
            url = db.public_url(record.paper.original_url)
            if not url:
                raise ValueError("Every paper must have a valid original HTTPS URL.")
            if db.is_syllabus_url(url) or connection.execute(
                "SELECT 1 FROM curriculum_courses WHERE source_url = ? LIMIT 1", (url.split("#", 1)[0],)
            ).fetchone():
                raise ValueError("A syllabus link cannot be imported as a question paper.")
            paper = record.paper.model_copy(update={
                "link_allowed": True,
                "view_allowed": False,
                "download_allowed": False,
                "analysis_allowed": False,
            })
            university = uploads.known_id(connection, "universities", {
                "code": paper.university_code, "name": paper.university,
            })
            if university is None:
                raise ValueError(f"The catalog already uses university code {paper.university_code}.")
            origin = "https://" + urlsplit(url).netloc.lower()
            source = connection.execute("""
                SELECT id FROM sources WHERE university_id = ? AND source_kind = ? AND name = ? AND base_url = ?
                ORDER BY id LIMIT 1
            """, (university["id"], record.source_kind, record.source_name, origin)).fetchone()
            source_id = source["id"] if source else connection.execute("""
                INSERT INTO sources (university_id, source_kind, name, base_url) VALUES (?, ?, ?, ?)
            """, (university["id"], record.source_kind, record.source_name, origin)).lastrowid
            exists = connection.execute("""
                SELECT 1 FROM paper_sources WHERE source_id = ? AND original_url = ? AND source_page = ?
            """, (source_id, url, record.source_page)).fetchone()
            if not exists:
                paper_id, _ = uploads.save_review(connection, None, paper, None, source_id,
                                                  source_page=record.source_page)
                connection.executemany("""
                    INSERT OR IGNORE INTO subject_aliases (subject_id, name)
                    SELECT subject_id, ? FROM papers WHERE id = ?
                """, [(name, paper_id) for name in record.subject_aliases])
                added += 1
    return {"added": added, "existing": len(records) - added}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--db", type=Path, default=os.getenv("CAMPUS_ORACLE_PYQ_DB") or "data/pyq/catalog.sqlite3")
    args = parser.parse_args()
    try:
        result = import_links(args.db, args.manifest)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Paper link import failed: {error}\n")
    print(f"Added {result['added']} paper links. Already cataloged: {result['existing']}.")


if __name__ == "__main__":
    main()
