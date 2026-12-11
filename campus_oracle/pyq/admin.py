"""Protected archive, catalog, and analysis maintenance."""

import json
import logging
import os
import secrets
import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Path as PathParameter, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from campus_oracle.pyq import db, ocr, publish, questions, sync, uploads
from campus_oracle.pyq.models import PaperCorrection, PaperReview, SubjectMappingReview, TopicReview

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


def require_admin(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    token = os.environ.get("CAMPUS_ORACLE_PYQ_ADMIN_TOKEN")
    if not token:
        raise HTTPException(503, "Question paper administration is disabled.")
    if credentials is None or not secrets.compare_digest(token.encode(), credentials.credentials.encode()):
        raise HTTPException(401, "Administrator authentication required.", headers={"WWW-Authenticate": "Bearer"})


router = APIRouter(prefix="/api/pyq/admin", tags=["Previous Year Papers Admin"], dependencies=[Depends(require_admin)])


def catalog_path(request: Request) -> Path:
    path = getattr(request.app.state, "pyq_db", None)
    if path is None:
        raise HTTPException(503, "The question paper catalog is unavailable.")
    return path


CatalogPath = Annotated[Path, Depends(catalog_path)]
UploadId = Annotated[int, PathParameter(ge=1, le=2**63 - 1)]


@router.get("/requests")
def requests_queue(catalog: CatalogPath, page: Annotated[int, Query(ge=1, le=10_000)] = 1):
    with db.connect(catalog, read_only=True) as connection:
        return [dict(row) for row in connection.execute("""
            SELECT * FROM paper_requests ORDER BY id DESC LIMIT 50 OFFSET ?
        """, ((page - 1) * 50,))]


@router.post("/sources/jntuh/sync")
def sync_jntuh(options: sync.SyncOptions, catalog: CatalogPath):
    try:
        return sync.synchronize(catalog, options)
    except sync.SyncBusy as error:
        raise HTTPException(409, str(error)) from None
    except sqlite3.Error:
        logger.exception("Could not synchronize the official JNTUH source")
        raise HTTPException(503, "The source catalog is unavailable.") from None


@router.get("/sources/jntuh/candidates")
def jntuh_candidates(catalog: CatalogPath, page: Annotated[int, Query(ge=1, le=10_000)] = 1):
    with db.connect(catalog, read_only=True) as connection:
        rows = connection.execute("""
            SELECT c.id, c.original_url, c.listing_url, c.metadata_json, c.discovered_at, c.upload_id,
                   (SELECT ps.paper_id FROM paper_sources ps WHERE ps.source_id = c.source_id
                    AND ps.original_url = c.original_url AND ps.verification_status = 'verified') AS paper_id
            FROM source_candidates c JOIN sources s ON s.id = c.source_id
            WHERE s.adapter = 'jntuh' ORDER BY c.id DESC LIMIT 50 OFFSET ?
        """, ((page - 1) * 50,))
        results = []
        for row in rows:
            entry = dict(row)
            entry["metadata"] = json.loads(entry.pop("metadata_json"))
            results.append(entry)
        return results


@router.post("/sources/candidates/{candidate_id}/publish")
def publish_official_link(candidate_id: UploadId, review: PaperReview, catalog: CatalogPath):
    try:
        paper_id, created = publish.publish_candidate(catalog, candidate_id, review)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {"paper_id": paper_id, "created": created}


@router.post("/papers/{paper_id}/ocr")
def extract_scanned_pages(
    paper_id: UploadId, catalog: CatalogPath,
    pages: Annotated[list[int] | None, Query(max_length=4)] = None,
):
    from campus_oracle.pyq.student import page_records, prep_paper

    with db.connect(catalog, read_only=True) as connection:
        paper = prep_paper(connection, paper_id)
        embedded = page_records(connection, catalog, paper)
        attempted = {row[0] for row in connection.execute(
            "SELECT page_number FROM pdf_ocr_attempts WHERE file_id = ?", (paper["file_id"],)
        )}
    if not embedded:
        raise HTTPException(422, "The stored PDF could not be read.")
    if pages and any(number < 1 or number > len(embedded) for number in pages):
        raise HTTPException(422, "OCR page numbers must be within the PDF.")
    missing = [n for n, text in enumerate(embedded, 1) if not text.strip()]
    selected = pages or [n for n in missing if n not in attempted][:4]
    root = uploads.storage_root(catalog).resolve()
    path = (root / (paper["sha256"] + ".pdf")).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "The stored PDF could not be found.")
    recognized, pages_ocr, errors = ocr.extract_textless(path, embedded, selected)
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        # Recheck permission after OCR, before saving derived text.
        prep_paper(connection, paper_id)
        connection.executemany("""
            INSERT INTO pdf_text_pages(file_id, page_number, text, method) VALUES (?, ?, ?, ?)
            ON CONFLICT(file_id, page_number) DO UPDATE SET text=excluded.text, method=excluded.method
            WHERE trim(pdf_text_pages.text) = ''
        """, ((paper["file_id"], n, text, "ocr" if n in pages_ocr else "embedded")
              for n, text in enumerate(recognized, 1)))
        previous_errors = {entry["page"]: entry["error"] for entry in errors}
        connection.executemany("""
            INSERT INTO pdf_ocr_attempts(file_id, page_number, error) VALUES (?, ?, ?)
            ON CONFLICT(file_id, page_number) DO UPDATE SET error=excluded.error, attempted_at=CURRENT_TIMESTAMP
        """, ((paper["file_id"], n, previous_errors.get(n)) for n in selected if n in missing))
        question_count = questions.refresh(connection, paper_id)
    remaining = [n for n, text in enumerate(recognized, 1) if not text.strip()]
    return {"ocr_pages": pages_ocr, "errors": errors, "question_count": question_count,
            "remaining": remaining, "unattempted": [n for n in remaining if n not in attempted and n not in selected]}


@router.get("/sources/jntuh/runs/{run_id}")
def jntuh_run(run_id: UploadId, catalog: CatalogPath, page: Annotated[int, Query(ge=1, le=10_000)] = 1):
    with db.connect(catalog, read_only=True) as connection:
        run = connection.execute("""
            SELECT r.id, r.started_at, r.finished_at, r.status
            FROM ingestion_runs r JOIN sources s ON s.id = r.source_id
            WHERE r.id = ? AND s.adapter = 'jntuh'
        """, (run_id,)).fetchone()
        if run is None:
            raise HTTPException(404, "JNTUH sync run not found.")
        events = connection.execute("""
            SELECT original_url, stage, outcome, detail, created_at FROM ingestion_events
            WHERE run_id = ? ORDER BY id LIMIT 50 OFFSET ?
        """, (run_id, (page - 1) * 50))
        return dict(run, events=[dict(event) for event in events], page=page)


@router.get("/sources/jntuh/runs")
def recent_runs(catalog: CatalogPath):
    with db.connect(catalog, read_only=True) as connection:
        return [dict(row) for row in connection.execute("""
            SELECT r.id, r.started_at, r.finished_at, r.status
            FROM ingestion_runs r JOIN sources s ON s.id = r.source_id
            WHERE s.adapter = 'jntuh' ORDER BY r.id DESC LIMIT 20
        """)]


@router.patch("/papers/{paper_id}")
def correct_paper(paper_id: UploadId, changes: PaperCorrection, catalog: CatalogPath):
    fields = changes.model_dump(exclude_unset=True)
    with db.connect(catalog) as connection:
        if not fields:
            raise HTTPException(422, "Supply at least one correction.")
        columns = ", ".join(f"{key} = ?" for key in fields)
        updated = connection.execute(
            f"UPDATE papers SET {columns} WHERE id = ? AND verification_status = 'verified'",
            [*fields.values(), paper_id],
        )
        if not updated.rowcount:
            raise HTTPException(404, "Question paper not found.")
    return {"paper_id": paper_id, "updated": list(fields)}


@router.put("/papers/{paper_id}/topics")
def update_topics(paper_id: UploadId, topics: Annotated[list[TopicReview], Body(max_length=30)],
                  catalog: CatalogPath, request: Request):
    with db.connect(catalog) as connection:
        paper = db.get_paper(connection, paper_id)
        if paper is None:
            raise HTTPException(404, "Question paper not found.")
        for topic in topics:
            label = " ".join(topic.label.casefold().split())
            matches = False
            for page in request.app.state.index.pages:
                metadata = page.get("metadata", {})
                if (
                    metadata.get("document_type") == "syllabus"
                    and paper["regulation"]
                    and str(metadata.get("regulation", "")).casefold() == paper["regulation"].casefold()
                    and metadata.get("official_url") == topic.syllabus_url
                    and page["page_number"] == topic.syllabus_page
                    and label in " ".join(page["text"].casefold().split())
                ):
                    matches = True
                    break
            if not (matches and db.public_url(topic.syllabus_url)):
                raise HTTPException(422, f"Topic {topic.label} must appear on the cited indexed syllabus page for this regulation.")
        connection.executemany("""
            INSERT INTO verified_subject_topics(subject_id, label, unit, syllabus_url, syllabus_page)
            SELECT subject_id, ?, ?, ?, ? FROM papers WHERE id = ?
            ON CONFLICT(subject_id, label) DO UPDATE SET
                unit=excluded.unit, syllabus_url=excluded.syllabus_url, syllabus_page=excluded.syllabus_page
        """, ((topic.label, topic.unit, topic.syllabus_url, topic.syllabus_page, paper_id) for topic in topics))
        if paper["analysis_available"]:
            questions.refresh(connection, paper_id)
    return {"paper_id": paper_id, "topics_updated": len(topics)}


@router.get("/subjects")
def mapping_subjects(catalog: CatalogPath):
    with db.connect(catalog, read_only=True) as connection:
        return [dict(row) for row in connection.execute("""
            SELECT s.id, s.name, s.code, u.code AS university, r.code AS regulation
            FROM subjects s JOIN universities u ON u.id = s.university_id
            LEFT JOIN regulations r ON r.id = s.regulation_id ORDER BY u.code, r.code, s.name
        """)]


@router.get("/subject-mappings")
def subject_mappings(catalog: CatalogPath):
    with db.connect(catalog, read_only=True) as connection:
        return [dict(row) for row in connection.execute("""
            SELECT * FROM subject_mappings ORDER BY left_subject_id, right_subject_id
        """)]


@router.put("/subject-mappings")
def save_mapping(mapping: SubjectMappingReview, catalog: CatalogPath):
    left, right = sorted((mapping.left_subject_id, mapping.right_subject_id))
    with db.connect(catalog) as connection:
        count = connection.execute("SELECT count(*) FROM subjects WHERE id IN (?, ?)", (left, right)).fetchone()[0]
        if count != 2:
            raise HTTPException(422, "Choose two distinct catalog subjects.")
        connection.execute("""
            INSERT INTO subject_mappings(left_subject_id, right_subject_id, relationship, confidence,
                                         verification_status, evidence_notes, reviewed_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(left_subject_id, right_subject_id) DO UPDATE SET
                relationship=excluded.relationship, confidence=excluded.confidence,
                verification_status=excluded.verification_status, evidence_notes=excluded.evidence_notes,
                reviewed_at=excluded.reviewed_at
        """, (left, right, mapping.relationship, mapping.confidence, mapping.verification_status, mapping.evidence_notes))
    return {"left_subject_id": left, "right_subject_id": right, "verification_status": mapping.verification_status}
