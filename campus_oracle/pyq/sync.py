"""Discover official paper links and stage permitted PDFs for administrator review."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
from http.client import HTTPException
from itertools import islice
from pathlib import Path
from urllib.error import URLError

from pydantic import BaseModel, ConfigDict, Field

from campus_oracle.pyq import db, uploads
from campus_oracle.pyq.models import ReviewText
from campus_oracle.pyq.sources import JNTUH_HOME, JntuhSource


class SyncOptions(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    regulation: ReviewText = "R18"
    term: ReviewText = "I-I"
    branch: ReviewText = "CSE"
    subject: ReviewText = "BASIC ELECTRICAL ENGINEERING"
    limit: int = Field(10, ge=1, le=20)
    download_permission: ReviewText | None = None


class SyncBusy(Exception):
    pass


def start_run(catalog):
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT OR IGNORE INTO universities(code, name) VALUES ('JNTUH', 'JNTUH')")
        source = connection.execute("SELECT id FROM sources WHERE adapter = 'jntuh' ORDER BY id LIMIT 1").fetchone()
        source_id = source["id"] if source else connection.execute("""
            INSERT INTO sources(university_id, name, source_kind, base_url, adapter, enabled)
            SELECT id, 'JNTUH Online Student Services', 'official', ?, 'jntuh', 1
            FROM universities WHERE code = 'JNTUH'
        """, (JNTUH_HOME,)).lastrowid
        connection.execute("""
            UPDATE ingestion_runs SET status = 'failed', finished_at = CURRENT_TIMESTAMP
            WHERE source_id = ? AND status = 'running' AND started_at < datetime('now', '-2 hours')
        """, (source_id,))
        if connection.execute(
            "SELECT 1 FROM ingestion_runs WHERE source_id = ? AND status = 'running'", (source_id,)
        ).fetchone():
            raise SyncBusy("Another JNTUH synchronization is running.")
        run_id = connection.execute("INSERT INTO ingestion_runs(source_id) VALUES (?)", (source_id,)).lastrowid
        return source_id, run_id


def record_event(catalog, run_id, url, stage, outcome, detail=None):
    with db.connect(catalog) as connection:
        connection.execute("""
            INSERT INTO ingestion_events(run_id, original_url, stage, outcome, detail) VALUES (?, ?, ?, ?, ?)
        """, (run_id, url, stage, outcome, detail))


def record_candidate(catalog, source_id, candidate):
    with db.connect(catalog) as connection:
        inserted = connection.execute("""
            INSERT OR IGNORE INTO source_candidates(source_id, original_url, listing_url, metadata_json)
            VALUES (?, ?, ?, ?)
        """, (source_id, candidate.original_url, candidate.listing_url, json.dumps(candidate.metadata())))
        row = connection.execute("""
            SELECT id, upload_id FROM source_candidates WHERE source_id = ? AND original_url = ?
        """, (source_id, candidate.original_url)).fetchone()
        return row, bool(inserted.rowcount)


def ingest_candidate(catalog, adapter, candidate, candidate_id):
    root = uploads.storage_root(catalog)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        pdf = Path(folder) / "incoming.pdf"
        output = Path(folder) / "pages.json"
        body = adapter.download(candidate)
        pdf.write_bytes(body)
        page_count = uploads.validate_pdf(pdf, output)
        pages = json.loads(output.read_text(encoding="utf-8"))
        upload, _ = uploads.register(catalog, pdf, hashlib.sha256(body).hexdigest(), len(body), page_count)
        with db.connect(catalog) as connection:
            connection.executemany("""
                INSERT OR IGNORE INTO pdf_text_pages(file_id, page_number, text)
                SELECT file_id, ?, ? FROM paper_uploads WHERE id = ?
            """, ((n, text, upload["id"]) for n, text in enumerate(pages, 1)))
            connection.execute("UPDATE source_candidates SET upload_id = ? WHERE id = ?", (upload["id"], candidate_id))
    return sum(not page.strip() for page in pages)


def synchronize(catalog, options, adapter_factory=JntuhSource):
    source_id, run_id = start_run(catalog)
    counts = dict(discovered=0, new_links=0, staged=0, skipped=0, failed=0)
    status = "failed"
    try:
        adapter = adapter_factory()
        raw = adapter.discover(options.regulation, options.term, options.branch, options.subject)
        candidates = {paper.original_url: paper for paper in islice(raw, 300)}
        if not candidates:
            raise ValueError("No question paper PDF links were found for this selection.")
        processed = 0
        for candidate in candidates.values():
            if processed >= options.limit:
                break
            saved, created = record_candidate(catalog, source_id, candidate)
            counts["discovered"] += 1
            counts["new_links"] += int(created)
            url = candidate.original_url
            if not options.download_permission or saved["upload_id"] is not None:
                counts["skipped"] += 1
                processed += int(created)
                reason = "Already staged" if saved["upload_id"] is not None else "Link-only sync"
                record_event(catalog, run_id, url, "ingestion", "skipped", reason)
                continue
            processed += 1
            try:
                textless = ingest_candidate(catalog, adapter, candidate, saved["id"])
                counts["staged"] += 1
                record_event(catalog, run_id, url, "ingestion", "succeeded",
                             f"Pages without embedded text: {textless}. Permission: {options.download_permission}")
            except (OSError, ValueError, HTTPException, subprocess.TimeoutExpired) as error:
                counts["failed"] += 1
                record_event(catalog, run_id, url, "ingestion", "failed", str(error))
        status = ("partial" if counts["staged"] or counts["skipped"] else "failed") if counts["failed"] else "succeeded"
    except (OSError, ValueError, HTTPException, URLError) as error:
        counts["failed"] += 1
        record_event(catalog, run_id, JNTUH_HOME, "discovery", "failed", str(error))
    finally:
        with db.connect(catalog) as connection:
            connection.execute("""
                UPDATE ingestion_runs SET status = ?, finished_at = CURRENT_TIMESTAMP WHERE id = ?
            """, (status, run_id))
    return {"run_id": run_id, "status": status, **counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.getenv("CAMPUS_ORACLE_PYQ_DB") or "data/pyq/catalog.sqlite3")
    for name, field in SyncOptions.model_fields.items():
        parser.add_argument("--" + name.replace("_", "-"), default=field.default, type=int if name == "limit" else str)
    args = vars(parser.parse_args())
    path = args.pop("db")
    db.migrate(path)
    result = synchronize(path, SyncOptions(**args))
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
