"""Check pilot inputs and back up the paper catalog with its referenced PDFs."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from campus_oracle.pyq import db, uploads


def pilot_status(path: Path):
    with db.connect(path, read_only=True) as connection:
        published = connection.execute("""
            SELECT p.id, p.file_id, f.sha256, u.code AS university, u.name AS university_name,
                   EXISTS (SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
                           AND ps.verification_status = 'verified' AND ps.analysis_allowed = 1) AS can_analyze,
                   EXISTS (SELECT 1 FROM pdf_text_pages t WHERE t.file_id = p.file_id
                           AND trim(t.text) != '') AS has_text
            FROM papers p JOIN subjects s ON s.id = p.subject_id JOIN universities u ON u.id = s.university_id
            LEFT JOIN pdf_files f ON f.id = p.file_id WHERE p.verification_status = 'verified'
        """).fetchall()
        mappings = connection.execute(
            "SELECT count(*) FROM subject_mappings WHERE verification_status = 'verified'"
        ).fetchone()[0]
    root = uploads.storage_root(path).resolve()
    stored = [paper for paper in published if paper["file_id"] is not None]
    available = {
        paper["id"] for paper in stored if stored_pdf(root, paper["sha256"]).is_file()
    }
    return {
        "published_papers": len(published),
        "annamacharya_papers": sum(p["university"].upper() == "AU"
                                  or p["university_name"].casefold().startswith("annamacharya university")
                                  for p in published),
        "link_only_papers": len(published) - len(stored),
        "missing_local_pdfs": len(stored) - len(available),
        "searchable_analysis_papers": sum(
            p["id"] in available and p["can_analyze"] and p["has_text"] for p in published
        ),
        "verified_subject_mappings": mappings,
        "gemini_key_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
    }


def stored_pdf(root: Path, digest: str) -> Path:
    path = (root / (digest + ".pdf")).resolve()
    if not path.is_relative_to(root):
        raise ValueError("A stored PDF resolves outside the catalog storage directory.")
    return path


def copy_pdf(source: Path, target: Path, expected_hash: str, expected_bytes: int):
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as input_file, target.open("xb") as output_file:
        while chunk := input_file.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
            output_file.write(chunk)
    if size != expected_bytes or digest.hexdigest() != expected_hash:
        raise ValueError(f"Stored PDF {source.name} does not match its catalog hash and size.")


def backup_catalog(source: Path, destination: Path):
    """Publish a complete backup directory only after every referenced file is checked."""
    source = source.resolve()
    destination = destination.resolve()
    storage = uploads.storage_root(source).resolve()
    if destination.is_relative_to(storage):
        raise ValueError("The backup must be outside the live PDF storage directory.")
    if destination.exists():
        raise FileExistsError(f"Backup destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as working:
        bundle = Path(working) / "bundle"
        bundle.mkdir()
        snapshot = bundle / source.name
        with db.connect(source, read_only=True) as live, db.connect(snapshot) as saved:
            live.backup(saved)
            if saved.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("The catalog snapshot failed SQLite's integrity check.")
            version = saved.execute("PRAGMA user_version").fetchone()[0]
            documents = saved.execute("SELECT sha256, byte_count FROM pdf_files ORDER BY id").fetchall()
        saved_storage = uploads.storage_root(snapshot)
        saved_storage.mkdir()
        for document in documents:
            digest, size = document
            copy_pdf(stored_pdf(storage, digest), saved_storage / (digest + ".pdf"), digest, size)
        manifest = {
            "catalog": snapshot.name,
            "schema_version": version,
            "pdf_storage": saved_storage.name,
            "pdf_count": len(documents),
        }
        (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        bundle.rename(destination)
    return manifest


def stage_data(catalog: Path, destination: Path):
    """Prepare an atomic data snapshot in the container's expected layout."""
    from campus_oracle.search import load_index
    from campus_oracle.web import ACADEMIC_SUPPLEMENT, WEBSITE_CORPUS, corpus_files, local_pdf, official_pdf_url

    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"Staging destination already exists: {destination}")
    if destination.is_relative_to(uploads.storage_root(catalog).resolve()):
        raise ValueError("The staging destination must be outside the live PDF storage directory.")
    syllabus, supplement = corpus_files()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as working:
        bundle = Path(working) / "data"
        processed = bundle / "processed"
        processed.mkdir(parents=True)
        staged_syllabus = processed / WEBSITE_CORPUS.name
        staged_supplement = processed / ACADEMIC_SUPPLEMENT.name if supplement else None
        shutil.copyfile(syllabus, staged_syllabus)
        if supplement and staged_supplement:
            shutil.copyfile(supplement, staged_supplement)
        index = load_index(staged_syllabus, staged_supplement)
        if not index.passages:
            raise ValueError("The staged corpus has no searchable text.")

        documents = {}
        for page in index.pages:
            documents.setdefault(page["source_filename"], page.get("metadata", {}))
        local_sources = []
        for filename, metadata in documents.items():
            if not official_pdf_url(metadata) and (source := local_pdf(filename)):
                raw = bundle / "raw"
                raw.mkdir(exist_ok=True)
                shutil.copyfile(source, raw / filename)
                local_sources.append(filename)

        papers = bundle / "pyq"
        manifest = backup_catalog(catalog, papers)
        staged_database = papers / "catalog.sqlite3"
        if manifest["catalog"] != staged_database.name:
            (papers / manifest["catalog"]).rename(staged_database)
            storage = uploads.storage_root(staged_database)
            (papers / manifest["pdf_storage"]).rename(storage)
            manifest.update(catalog=staged_database.name, pdf_storage=storage.name)
            (papers / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        bundle.rename(destination)
    return {"destination": str(destination), "indexed_pages": len(index.pages),
            "indexed_documents": len(documents), "local_source_pdfs": sorted(local_sources),
            "stored_paper_pdfs": manifest["pdf_count"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.getenv("CAMPUS_ORACLE_PYQ_DB") or "data/pyq/catalog.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    backup = commands.add_parser("backup")
    backup.add_argument("destination", type=Path)
    stage = commands.add_parser("stage")
    stage.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "status":
            result = pilot_status(args.db)
        elif args.command == "backup":
            result = backup_catalog(args.db, args.destination)
        else:
            result = stage_data(args.db, args.destination)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Pilot check failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
