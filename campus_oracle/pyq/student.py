"""Discovery, direct PDF publishing, and paper-grounded exam preparation."""

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from campus_oracle.answer import ProviderError, ProviderTimeout, answer_question
from campus_oracle.pyq import db, questions, uploads
from campus_oracle.pyq.admin import CatalogPath
from campus_oracle.pyq.models import Code, ExamType, FilterText, Paper, PaperReview, ReviewText, SearchText
from campus_oracle.pyq.routes import Catalog, PaperId
from campus_oracle.search import SearchIndex

router = APIRouter(prefix="/api/pyq", tags=["Paper discovery and exam preparation"])
upload_slots = BoundedSemaphore(2)
analysis_slots = BoundedSemaphore(2)
MAX_BYTES = 25 * 1024 * 1024
logger = logging.getLogger(__name__)


@router.get("/discover")
def discover(connection: Catalog):
    papers = [Paper.model_validate(paper) for paper in db.recent_papers(connection)]
    counts = Counter()
    for row in connection.execute("""
        SELECT c.metadata_json FROM source_candidates c JOIN sources s ON s.id = c.source_id
        WHERE s.source_kind = 'official'
    """):
        subject = json.loads(row[0]).get("subject")
        if subject:
            counts[subject.title() if subject.isupper() else subject] += 1
    return {"papers": papers, "subjects": [{"name": name, "discovered": total}
                                           for name, total in counts.most_common(6)]}


@router.get("/subjects")
def subjects(connection: Catalog, q: Annotated[str, Query(min_length=2, max_length=120)]):
    term = " ".join(db.paper_search_terms(q))
    if not term:
        return []
    return [dict(row) for row in connection.execute("""
        WITH choices AS (
        SELECT s.name, s.code FROM subjects s WHERE (
            EXISTS (SELECT 1 FROM papers p WHERE p.subject_id = s.id AND p.verification_status = 'verified')
            OR EXISTS (SELECT 1 FROM subject_mappings m WHERE m.verification_status = 'verified'
                       AND (m.left_subject_id = s.id OR m.right_subject_id = s.id))
        )
        AND (instr(lower(s.name), lower(?)) > 0 OR instr(lower(s.code), lower(?)) > 0
             OR EXISTS (SELECT 1 FROM subject_aliases a WHERE a.subject_id = s.id
                        AND instr(lower(a.name), lower(?)) > 0))
        UNION SELECT c.name, c.code FROM curriculum_courses c
        WHERE instr(lower(c.name), lower(?)) > 0 OR instr(lower(c.code), lower(?)) > 0
        )
        SELECT name, code FROM choices
        ORDER BY CASE WHEN instr(lower(code), ?) = 1 THEN 0 ELSE 1 END, name, code LIMIT 10
    """, (term, term, term, term, term, term))]


@router.get("/curriculum")
def curriculum(connection: Catalog, branch: Code, regulation: Code | None = None):
    return [dict(row) for row in connection.execute("""
        SELECT c.branch, c.regulation, c.semester, c.code, c.name, c.source_url, c.source_page,
               (SELECT count(DISTINCT p.id) FROM papers p
                JOIN subjects s ON s.id = p.subject_id
                JOIN universities u ON u.id = s.university_id
                JOIN regulations r ON r.id = s.regulation_id
                JOIN paper_offerings po ON po.paper_id = p.id
                JOIN subject_offerings o ON o.id = po.offering_id
                JOIN branches b ON b.id = o.branch_id
                WHERE p.verification_status = 'verified' AND u.code = 'AU' AND r.code = c.regulation
                  AND b.code = c.branch AND o.semester = c.semester AND (
                    s.code = c.code OR EXISTS (
                      SELECT 1 FROM subject_aliases a WHERE a.subject_id = s.id AND a.name = c.code
                    )
                  )) AS paper_count
        FROM curriculum_courses c
        WHERE c.branch = ? AND (? IS NULL OR c.regulation = ?)
        ORDER BY c.regulation, c.semester, c.name, c.code
    """, (branch, regulation, regulation))]


@router.get("/references", response_model=list[Paper])
def practice_references(connection: Catalog, q: SearchText, university: Code, regulation: Code | None = None):
    return db.mapped_reference_papers(connection, q, university, regulation)


class PaperRequest(BaseModel):
    subject: ReviewText
    university: FilterText | None = None
    exam_year: int | None = Field(None, ge=1900, le=2100)


class Submission(BaseModel):
    subject: ReviewText
    university: Code = "AU"
    subject_code: FilterText | None = None
    branch: Code | None = None
    regulation: Code | None = None
    semester: int | None = Field(None, ge=1, le=8)
    exam_year: int | None = Field(None, ge=1900, le=2100)
    exam_type: ExamType | None = None
    public_consent: bool = False
    analysis_allowed: bool = False


@router.post("/requests", status_code=202)
def request_paper(details: PaperRequest, catalog: CatalogPath):
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("""
            SELECT count(*) FROM paper_requests WHERE requested_at >= datetime('now', '-1 hour')
        """).fetchone()[0] >= 60:
            raise HTTPException(429, "Too many paper requests. Try again later.")
        connection.execute("""
            INSERT OR IGNORE INTO paper_requests(subject, university, exam_year) VALUES (?, ?, ?)
        """, (details.subject, details.university or "", details.exam_year or 0))
    return {"status": "received"}


def upload_review(path, tags):
    with db.connect(path, read_only=True) as connection:
        university = connection.execute("SELECT name FROM universities WHERE code = ?", (tags.university,)).fetchone()
        if university is None and tags.university != "AU":
            raise HTTPException(422, "Choose a university listed in the catalog.")
        branch = connection.execute("SELECT name FROM branches WHERE code = ?", (tags.branch,)).fetchone()
        name = branch[0] if branch else db.AU_BRANCHES.get(tags.branch)
        if tags.branch and not name:
            known = db.catalog_filters(connection)["branch"]
            name = next((option["label"] for option in known if option["value"] == tags.branch), None)
            if not name:
                raise HTTPException(422, "Choose a branch listed in the catalog.")
    if tags.semester and not tags.branch:
        raise HTTPException(422, "Choose a branch when specifying a semester.")
    offerings = [{"branch": name, "branch_code": tags.branch, "semester": tags.semester,
                  "academic_year": (tags.semester + 1) // 2 if tags.semester else None}] if tags.branch else []
    return PaperReview(
        university=university[0] if university else "Annamacharya University",
        university_code=tags.university, degree="B.Tech", subject=tags.subject, subject_code=tags.subject_code,
        regulation=tags.regulation, exam_year=tags.exam_year, exam_type=tags.exam_type, offerings=offerings,
        permission_notes="Uploader confirmed permission to publish and share the PDF.",
        view_allowed=True, download_allowed=True, analysis_allowed=tags.analysis_allowed,
    )


async def copy_pdf(request, stream):
    digest = hashlib.sha256()
    length = 0
    async for chunk in request.stream():
        length += len(chunk)
        if length > MAX_BYTES:
            raise HTTPException(413, "PDF uploads are limited to 25 MiB.")
        digest.update(chunk)
        stream.write(chunk)
    return digest.hexdigest(), length


@router.post("/submissions", status_code=201, openapi_extra={"requestBody": {
    "required": True, "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
}})
async def submit_pdf(request: Request, tags: Annotated[Submission, Query()], catalog: CatalogPath):
    if os.getenv("CAMPUS_ORACLE_DEMO_MODE") == "1":
        raise HTTPException(403, "Public uploads are disabled in this demo.")
    if not tags.public_consent:
        raise HTTPException(422, "Confirm that you have permission to publish and share this PDF.")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/pdf":
        raise HTTPException(415, "Send the PDF as application/pdf.")
    incoming = request.headers.get("content-length", "")
    if incoming.isascii() and incoming.isdigit() and (len(incoming) > 12 or int(incoming) > MAX_BYTES):
        raise HTTPException(413, "PDF uploads are limited to 25 MiB.")
    if not upload_slots.acquire(blocking=False):
        raise HTTPException(429, "Uploads are busy. Try again later.")
    try:
        review = await run_in_threadpool(upload_review, catalog, tags)
        root = uploads.storage_root(catalog)
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as directory:
            pdf = Path(directory) / "input.pdf"
            output = Path(directory) / "pages.json" if review.analysis_allowed else None
            with pdf.open("wb") as stream:
                digest, length = await asyncio.wait_for(copy_pdf(request, stream), timeout=45)
            try:
                pages = await run_in_threadpool(uploads.validate_pdf, pdf, output, public=True)
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            extracted = json.loads(output.read_text(encoding="utf-8")) if output else None
            result, created = await run_in_threadpool(uploads.register, catalog, pdf, digest, length, pages, review, extracted)
        if not created:
            raise HTTPException(409, "This PDF has already been uploaded.")
        return {"status": "published", "paper_id": result["paper_id"]}
    except (asyncio.TimeoutError, subprocess.TimeoutExpired):
        raise HTTPException(422, "The PDF upload or validation timed out.") from None
    except uploads.SubmissionLimit as error:
        raise HTTPException(429, str(error)) from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    except (OSError, sqlite3.Error):
        logger.exception("Could not publish a question paper")
        raise HTTPException(503, "Could not store the question paper.") from None
    finally:
        upload_slots.release()


PREP_SCOPE = """
    FROM papers p JOIN pdf_files f ON f.id = p.file_id
    WHERE p.verification_status = 'verified'
    AND EXISTS (SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
                AND ps.verification_status = 'verified' AND ps.analysis_allowed = 1)
"""


def prep_paper(connection, paper_id):
    row = connection.execute(
        "SELECT p.id, p.subject_id, p.exam_year, p.file_id, f.sha256, f.page_count " + PREP_SCOPE + " AND p.id = ?",
        (paper_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Analysis is unavailable for this paper.")
    return row


def page_records(connection, catalog, paper):
    stored = connection.execute("""
        SELECT page_number, text FROM pdf_text_pages WHERE file_id = ? ORDER BY page_number
    """, (paper["file_id"],)).fetchall()
    if stored:
        records = {row["page_number"]: row["text"] for row in stored}
        return [records.get(number, "") for number in range(1, max(paper["page_count"] or 0, max(records)) + 1)]
    root = uploads.storage_root(catalog).resolve()
    pdf = (root / (paper["sha256"] + ".pdf")).resolve()
    if not pdf.is_relative_to(root) or not pdf.is_file():
        return []
    try:
        with tempfile.TemporaryDirectory(dir=root) as directory:
            output = Path(directory) / "pages.json"
            uploads.validate_pdf(pdf, output)
            return json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


class AnalysisQuestion(BaseModel):
    question: SearchText
    scope: Literal["paper", "subject"] = "paper"


@router.post("/papers/{paper_id}/analyze")
def analyze(paper_id: PaperId, body: AnalysisQuestion, connection: Catalog, catalog: CatalogPath):
    paper = prep_paper(connection, paper_id)
    if not analysis_slots.acquire(blocking=False):
        raise HTTPException(429, "Paper analysis is busy. Try again later.")
    try:
        sources = [paper]
        if body.scope == "subject":
            latest = connection.execute("SELECT max(p.exam_year) " + PREP_SCOPE + " AND p.subject_id = ?",
                                        (paper["subject_id"],)).fetchone()[0]
            if latest is not None:
                sources = connection.execute(
                    "SELECT p.id, p.subject_id, p.exam_year, p.file_id, f.sha256, f.page_count " + PREP_SCOPE + """
                    AND p.subject_id = ? AND p.exam_year BETWEEN ? AND ?
                    ORDER BY p.exam_year DESC, p.exam_month DESC, p.id DESC LIMIT 8
                    """, (paper["subject_id"], latest - 2, latest),
                ).fetchall()
        pages = []
        citations = {}
        for source in sources:
            filename = f"paper-{source['id']}.pdf"
            if body.scope == "paper":
                records = enumerate(page_records(connection, catalog, source), 1)
            else:
                records = connection.execute("""
                    SELECT page_number, text FROM pdf_text_pages WHERE file_id = ? ORDER BY page_number
                """, (source["file_id"],))
            evidence = [{"source_filename": filename, "page_number": number, "text": text}
                        for number, text in records if text.strip()]
            if not evidence:
                continue
            pages.extend(evidence)
            citations[filename] = {
                "exam_year": source["exam_year"],
                "pdf_url": f"/api/pyq/papers/{source['id']}/pdf"
                if db.approved_file(connection, source["id"], download=False) else None,
                "ocr_pages": [row[0] for row in connection.execute("""
                    SELECT page_number FROM pdf_text_pages WHERE file_id = ? AND method = 'ocr' ORDER BY page_number
                """, (source["file_id"],))],
            }
        if not pages:
            return {"claims": [], "message": "This paper has no searchable text. Scanned copies may need OCR.",
                    "exam_year": paper["exam_year"]}
        try:
            claims = answer_question(SearchIndex(pages), body.question)
        except ProviderTimeout as error:
            raise HTTPException(504, str(error)) from None
        except ProviderError as error:
            raise HTTPException(503, str(error)) from None
        return {"claims": claims, "exam_year": paper["exam_year"], "sources": citations,
                "message": None if claims else "This paper does not contain enough evidence to answer that question."}
    finally:
        analysis_slots.release()


@router.get("/papers/{paper_id}/questions")
def extracted_questions(paper_id: PaperId, connection: Catalog):
    prep_paper(connection, paper_id)
    return [dict(row) for row in connection.execute("""
        SELECT question_number, text, marks, answer_type, page_start, page_end,
               unit_number, syllabus_url, syllabus_page
        FROM questions WHERE paper_id = ? ORDER BY ordinal
    """, (paper_id,))]


@router.get("/papers/{paper_id}/related")
def related(paper_id: PaperId, connection: Catalog):
    verified = connection.execute(
        "SELECT subject_id FROM papers WHERE id = ? AND verification_status = 'verified'", (paper_id,)
    ).fetchone()
    if verified is None:
        raise HTTPException(404, "Question paper not found.")
    subject_id = verified[0]
    rows = connection.execute("""
        SELECT other.id, other.exam_year, s.name AS subject, u.name AS university, r.code AS regulation,
               CASE WHEN other.subject_id = ? THEN 'same subject' ELSE m.relationship END AS relationship
        FROM papers other JOIN subjects s ON s.id = other.subject_id
        JOIN universities u ON u.id = s.university_id LEFT JOIN regulations r ON r.id = s.regulation_id
        LEFT JOIN subject_mappings m ON m.verification_status = 'verified' AND (
            (m.left_subject_id = ? AND m.right_subject_id = other.subject_id) OR
            (m.right_subject_id = ? AND m.left_subject_id = other.subject_id))
        WHERE other.verification_status = 'verified' AND other.id != ?
          AND (other.subject_id = ? OR m.relationship IS NOT NULL)
        ORDER BY other.subject_id = ? DESC, other.exam_year DESC, other.id DESC LIMIT 12
    """, (subject_id, subject_id, subject_id, paper_id, subject_id, subject_id))
    return [dict(row) for row in rows]


@router.get("/papers/{paper_id}/frequency")
def frequency(paper_id: PaperId, connection: Catalog):
    paper = prep_paper(connection, paper_id)
    # Use text already extracted during ingestion. Match the same catalog subject and regulation.
    dates = connection.execute("SELECT max(p.exam_year) " + PREP_SCOPE + " AND p.subject_id = ?",
                               (paper["subject_id"],)).fetchone()
    if dates[0] is None:
        return {"paper_count": 0, "repeated": []}
    matches = connection.execute("""
        SELECT p.id, p.exam_year, t.page_number, t.text
        FROM papers p JOIN pdf_files f ON f.id = p.file_id JOIN pdf_text_pages t ON t.file_id = f.id
        WHERE p.subject_id = ? AND p.exam_year BETWEEN ? AND ? AND p.verification_status = 'verified'
        AND EXISTS (SELECT 1 FROM paper_sources s WHERE s.paper_id = p.id
                    AND s.verification_status = 'verified' AND s.analysis_allowed = 1)
        ORDER BY p.id, t.page_number
    """, (paper["subject_id"], dates[0] - 2, dates[0]))
    found = defaultdict(dict)
    units = defaultdict(set)
    topics = connection.execute("""
        SELECT label, unit, syllabus_url, syllabus_page FROM verified_subject_topics
        WHERE subject_id = ? ORDER BY label
    """, (paper["subject_id"],)).fetchall()
    topic_terms = [(topic, re.sub(r"\W+", " ", topic["label"].casefold()).strip()) for topic in topics]
    topic_hits = defaultdict(dict)
    labels = {}
    has_text = set()
    for (paper_id, exam_year), entries in groupby(matches, key=lambda row: (row["id"], row["exam_year"])):
        pages = [(row["page_number"], row["text"]) for row in entries]
        if not any(text.strip() for _, text in pages):
            continue
        has_text.add(paper_id)
        for question in questions.parse_questions(pages, topics):
            key, unit = question["normalized"], question["unit"]
            citation = {"paper_id": paper_id, "exam_year": exam_year, "page": question["start"]}
            labels.setdefault(key, question["text"])
            found[key].setdefault(paper_id, dict(citation, unit=unit))
            if unit is not None:
                units[unit].add(paper_id)
            for topic, term in topic_terms:
                if term and f" {term} " in f" {key} ":
                    topic_hits[topic["label"]].setdefault(paper_id, citation)
    repeated = [{"question": labels[key], "count": len(entries), "citations": list(entries.values())}
                for key, entries in sorted(found.items(), key=lambda item: -len(item[1])) if len(entries) > 1][:10]
    topic_counts = [dict(topic, count=len(topic_hits[topic["label"]]),
                         citations=list(topic_hits[topic["label"]].values())) for topic in topics]
    topic_counts.sort(key=lambda item: -item["count"])
    return {"paper_count": len(has_text), "from_year": dates[0] - 2, "to_year": dates[0], "repeated": repeated,
            "topics": topic_counts,
            "units": [{"unit": unit, "count": len(ids)} for unit, ids in sorted(units.items())]}
