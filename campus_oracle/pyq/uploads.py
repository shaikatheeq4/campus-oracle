"""Private, content-addressed storage and transactional paper review."""

import os
import subprocess
import sys
from pathlib import Path

from campus_oracle.pyq import db, questions
from campus_oracle.pyq.models import PaperReview


def storage_root(catalog: Path) -> Path:
    return catalog.parent / (catalog.name + "-files")


def document_worker_environment():
    """Pass runtime settings without giving PDF parsers the server's credentials."""
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL",
               "TESSDATA_PREFIX", "CAMPUS_ORACLE_OCR_LANGUAGE"}
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def validate_pdf(path: Path, text_output: Path | None = None, *, public: bool = False) -> int:
    checker = Path(__file__).with_name("pdf_check.py").resolve()
    command = [sys.executable, "-I", str(checker), str(path.resolve())]
    if text_output is not None:
        command.append(str(text_output.resolve()))
    if public:
        command.append("--public")
    result = subprocess.run(
        command,
        capture_output=True, timeout=20, check=False, env=document_worker_environment(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode == 2:
        raise ValueError("Public PDFs cannot contain active forms, scripts, or attachments.")
    if result.returncode == 3:
        raise ValueError("This PDF appears to be a syllabus. Upload a previous exam question paper.")
    if result.returncode != 0 or not result.stdout.strip().isdigit():
        raise ValueError("Upload must be a readable, unencrypted PDF with 1–100 pages.")
    return int(result.stdout)


UPLOAD_COLUMNS = """
    SELECT u.id, u.status, u.paper_id, u.uploaded_at, u.reviewed_at,
           f.sha256, f.page_count, f.byte_count
    FROM paper_uploads u JOIN pdf_files f ON f.id = u.file_id
"""


def register(catalog: Path, temporary: Path, digest: str, size: int, pages: int,
             publication: PaperReview | None = None, extracted: list[str] | None = None):
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        record = connection.execute(
            UPLOAD_COLUMNS + " WHERE f.sha256 = ?", (digest,)
        ).fetchone()
        if record and (publication is None or record["status"] != "pending"):
            return dict(record), False
        if publication is not None and connection.execute("""
            SELECT count(*) FROM student_submissions
            WHERE submitted_at >= datetime('now', '-1 hour')
        """).fetchone()[0] >= 20:
            raise SubmissionLimit("The upload limit has been reached. Try again later.")
        key = digest + ".pdf"
        file_id = connection.execute("""
            INSERT INTO pdf_files(sha256, storage_key, byte_count, page_count)
            VALUES (?, ?, ?, ?) ON CONFLICT(sha256) DO NOTHING
        """, (digest, key, size, pages))
        # A future source adapter can already have registered the same file.
        file_row = connection.execute("SELECT id, storage_key FROM pdf_files WHERE sha256 = ?", (digest,)).fetchone()
        destination = storage_root(catalog) / key
        if not file_id.rowcount and (file_row["storage_key"] != key or not destination.is_file()):
            raise ValueError("The matching file already belongs to a different storage location.")
        upload_id = record["id"] if record else connection.execute(
            "INSERT INTO paper_uploads(file_id) VALUES (?)", (file_row["id"],)
        ).lastrowid
        if publication is not None:
            paper_id, _ = save_review(connection, file_row["id"], publication, upload_id, community=True)
            if extracted is not None:
                connection.executemany(
                    "INSERT OR IGNORE INTO pdf_text_pages(file_id, page_number, text) VALUES (?, ?, ?)",
                    ((file_row["id"], n, text) for n, text in enumerate(extracted, 1)),
                )
                questions.refresh(connection, paper_id)
            connection.execute("INSERT OR REPLACE INTO student_submissions(upload_id, metadata_json) VALUES (?, ?)",
                               (upload_id, publication.model_dump_json(exclude_none=True)))
            connection.execute("UPDATE paper_uploads SET status = 'approved', paper_id = ? WHERE id = ?",
                               (paper_id, upload_id))
        if file_id.rowcount:
            os.replace(temporary, destination)
        return dict(connection.execute(UPLOAD_COLUMNS + " WHERE u.id = ?", (upload_id,)).fetchone()), True


class SubmissionLimit(Exception):
    pass


def known_id(connection, table, entry):
    # The table and column names are fixed by the callers in this module.
    columns = ", ".join(entry)
    marks = ", ".join("?" for _ in entry)
    connection.execute(f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({marks})", tuple(entry.values()))
    return connection.execute(
        f"SELECT id FROM {table} WHERE " + " AND ".join(f"{key} IS ?" for key in entry), tuple(entry.values())
    ).fetchone()


def save_review(connection, file_id, review: PaperReview, upload_id: int | None, catalog_source_id=None,
                *, community=False, source_page=0):
    university = known_id(connection, "universities", {"code": review.university_code, "name": review.university})
    if university is None:
        raise ValueError("This university code already belongs to a different university name.")
    university_id = university["id"]
    regulation_id = None
    if review.regulation:
        regulation_id = known_id(connection, "regulations", {
            "university_id": university_id, "degree": review.degree, "code": review.regulation,
        })["id"]

    subject = connection.execute("""
        SELECT id, name FROM subjects
        WHERE university_id = ? AND degree = ? AND regulation_id IS ?
        AND ((? IS NOT NULL AND code = ?) OR (? IS NULL AND code IS NULL AND name = ?))
        ORDER BY id LIMIT 1
    """, (university_id, review.degree, regulation_id,
          review.subject_code, review.subject_code, review.subject_code, review.subject)).fetchone()
    if subject is None:
        subject_id = connection.execute("""
            INSERT INTO subjects(university_id, degree, regulation_id, name, code) VALUES (?, ?, ?, ?, ?)
        """, (university_id, review.degree, regulation_id, review.subject, review.subject_code)).lastrowid
    else:
        if subject["name"].casefold() != review.subject.casefold():
            raise ValueError("This subject code already belongs to a different subject name in this regulation.")
        subject_id = subject["id"]

    candidate_ids = []
    if review.exam_year and review.exam_type and (review.exam_month or review.exam_session):
        candidate_ids = [row["id"] for row in connection.execute("""
            SELECT id FROM papers WHERE subject_id = ? AND exam_year = ? AND exam_type = ?
            AND exam_month IS ? AND exam_session IS ? AND paper_code IS ? AND paper_set IS ?
            AND verification_status = 'verified'
        """, (subject_id, review.exam_year, review.exam_type, review.exam_month,
              review.exam_session, review.paper_code, review.paper_set))]

    paper_id = connection.execute("""
        INSERT INTO papers(subject_id, file_id, exam_year, exam_month, exam_session, exam_type,
                           paper_code, paper_set, maximum_marks, duration_minutes, verification_status, solved, community_upload)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'verified', ?, ?)
    """, (subject_id, file_id, review.exam_year, review.exam_month, review.exam_session, review.exam_type,
          review.paper_code, review.paper_set, review.maximum_marks, review.duration_minutes, review.solved, community)).lastrowid
    for offering in review.offerings:
        branch = known_id(connection, "branches", {"code": offering.branch_code, "name": offering.branch})
        if branch is None:
            raise ValueError("This branch code already belongs to a different branch name.")
        offering_id = known_id(connection, "subject_offerings", {
            "subject_id": subject_id, "branch_id": branch["id"], "academic_year": offering.academic_year,
            "semester": offering.semester,
        })["id"]
        connection.execute("INSERT OR IGNORE INTO paper_offerings VALUES (?, ?, ?)", (paper_id, subject_id, offering_id))

    source = {"id": catalog_source_id} if catalog_source_id is not None else None
    if source is None and not community:
        source = connection.execute("""
        SELECT c.source_id AS id FROM source_candidates c JOIN sources s ON s.id = c.source_id
        WHERE c.upload_id = ? AND c.original_url = ? AND s.university_id = ?
        """, (upload_id, review.original_url, university_id)).fetchone()
    source_name = "Community upload" if community else "Manual upload"
    if source is None:
        source = connection.execute("""
        SELECT id FROM sources WHERE university_id = ? AND source_kind = 'manual' AND name = ?
        ORDER BY id LIMIT 1
        """, (university_id, source_name)).fetchone()
    source_id = source["id"] if source else connection.execute("""
        INSERT INTO sources(university_id, name, source_kind) VALUES (?, ?, 'manual')
    """, (university_id, source_name)).lastrowid
    if review.original_url and connection.execute(
        "SELECT 1 FROM paper_sources WHERE source_id = ? AND original_url = ? AND source_page = ?",
        (source_id, review.original_url, source_page),
    ).fetchone():
        raise ValueError("That original URL is already registered for this university.")
    connection.execute("""
        INSERT INTO paper_sources(paper_id, source_id, original_url, publication_date, verification_status,
                                  link_allowed, storage_allowed, permission_notes, view_allowed, download_allowed,
                                  analysis_allowed, source_page)
        VALUES (?, ?, ?, ?, 'verified', ?, ?, ?, ?, ?, ?, ?)
    """, (paper_id, source_id, review.original_url, review.publication_date.isoformat() if review.publication_date else None,
          review.link_allowed, file_id is not None, review.permission_notes,
          review.view_allowed, review.download_allowed, review.analysis_allowed, source_page))
    return paper_id, candidate_ids
