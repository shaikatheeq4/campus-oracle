"""SQLite migrations and queries for the public paper catalog."""

import json
import sqlite3
from contextlib import contextmanager
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from campus_oracle.pyq.models import PaperFilters

MIGRATIONS = Path(__file__).with_name("migrations")

PAPER_SCOPE = """
    FROM papers p
    JOIN subjects s ON s.id = p.subject_id
    JOIN universities u ON u.id = s.university_id
    LEFT JOIN regulations r ON r.id = s.regulation_id
"""

PAPER_COLUMNS = """
    SELECT p.id, u.name AS university, u.code AS university_code, s.degree,
           r.code AS regulation, s.name AS subject, s.code AS subject_code,
           p.exam_year, p.exam_month, p.exam_session, p.exam_type, p.paper_code,
           p.paper_set, p.maximum_marks, p.duration_minutes,
           CASE WHEN p.community_upload = 1 THEN 'community' ELSE p.verification_status END AS verification_status,
           p.solved,
           p.file_id IS NOT NULL AND EXISTS (
               SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
               AND ps.verification_status = 'verified' AND ps.analysis_allowed = 1
           ) AS analysis_available,
           CASE WHEN p.file_id IS NOT NULL AND EXISTS (
               SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
               AND ps.verification_status = 'verified' AND ps.storage_allowed = 1 AND ps.view_allowed = 1
           ) THEN '/api/pyq/papers/' || p.id || '/pdf' END AS pdf_url,
           CASE WHEN p.file_id IS NOT NULL AND EXISTS (
               SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
               AND ps.verification_status = 'verified' AND ps.storage_allowed = 1 AND ps.download_allowed = 1
           ) THEN '/api/pyq/papers/' || p.id || '/download' END AS download_url
"""

OFFERINGS = """
    FROM paper_offerings po
    JOIN subject_offerings o ON o.id = po.offering_id
    JOIN branches b ON b.id = o.branch_id
"""

SYLLABUS_LINK = """(is_syllabus_url(ps.original_url) OR EXISTS (
    SELECT 1 FROM curriculum_courses c
    WHERE c.source_url = substr(ps.original_url || '#', 1, instr(ps.original_url || '#', '#') - 1)
))"""

PAPER_ACCESS = f"""EXISTS (
    SELECT 1 FROM paper_sources ps
    WHERE ps.paper_id = p.id AND ps.verification_status = 'verified' AND (
        (ps.link_allowed = 1 AND public_url(ps.original_url) IS NOT NULL AND NOT {SYLLABUS_LINK})
        OR (p.file_id IS NOT NULL AND ps.storage_allowed = 1
            AND (ps.view_allowed = 1 OR ps.download_allowed = 1))
    )
)"""

PUBLIC_PAPER = f"""p.verification_status = 'verified' AND ({PAPER_ACCESS} OR NOT EXISTS (
    SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
    AND ps.verification_status = 'verified' AND {SYLLABUS_LINK}
))"""

OFFICIAL_PAPER_LINK = f"""EXISTS (
    SELECT 1 FROM paper_sources ps JOIN sources src ON src.id = ps.source_id
    WHERE ps.paper_id = p.id AND ps.verification_status = 'verified'
      AND ps.link_allowed = 1 AND src.source_kind = 'official'
      AND public_url(ps.original_url) IS NOT NULL AND NOT {SYLLABUS_LINK}
)"""

PRACTICE_PAPER = f"""p.verification_status = 'verified' AND u.code <> 'AU'
    AND s.degree = 'B.Tech' AND {OFFICIAL_PAPER_LINK}"""


def paper_title(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold().replace("&", " and ")))


@contextmanager
def connect(path: Path, *, read_only: bool = False):
    target = path.resolve().as_uri() + "?mode=ro" if read_only else str(path)
    # FastAPI can enter and exit a request's dependency on different worker threads.
    connection = sqlite3.connect(target, uri=read_only, timeout=5, check_same_thread=not read_only)
    try:
        connection.row_factory = sqlite3.Row
        connection.create_function("is_syllabus_url", 1, is_syllabus_url, deterministic=True)
        connection.create_function("public_url", 1, public_url, deterministic=True)
        connection.create_function("paper_title", 1, paper_title, deterministic=True)
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def migration_statements(script: str):
    statement = ""
    for character in script:
        statement += character
        if character == ";" and sqlite3.complete_statement(statement):
            yield statement
            statement = ""
    if statement.strip():
        raise ValueError("A PYQ migration ends with an incomplete SQL statement.")


def migrate(path: Path):
    migrations = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
    versions = [int(file.name.split("_", 1)[0]) for file in migrations]
    if not versions or versions != list(range(1, len(versions) + 1)):
        raise ValueError("PYQ migration versions must start at 1 and be consecutive.")

    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as connection:
        # Lock before reading the version so concurrent startups cannot apply the same update.
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute("PRAGMA user_version").fetchone()[0]
        if current > versions[-1]:
            raise ValueError("The PYQ database uses a newer schema than this application.")
        for version, file in zip(versions, migrations):
            if version > current:
                for statement in migration_statements(file.read_text(encoding="utf-8")):
                    connection.execute(statement)
                connection.execute(f"PRAGMA user_version = {version}")


def paper_search_terms(query):
    words = re.findall(r"[^\W_]+", query.casefold())
    if not words:
        return [query.strip().casefold()] if query.strip() else []
    query = " ".join(words)
    query = re.sub(r"\b(?:pyqs?|previous year(?: question)? papers?|question papers?)\b", " ", query)
    return [word for word in query.split() if word != "for"]


def paper_conditions(filters: PaperFilters, *, accessible_only=False):
    where = ["p.verification_status = 'verified'", PAPER_ACCESS] if accessible_only else [PUBLIC_PAPER]
    values = []
    for column, value in (
        ("u.code", filters.university),
        ("s.degree", filters.degree),
        ("r.code", filters.regulation),
        ("p.exam_year", filters.exam_year),
        ("p.exam_type", filters.exam_type),
    ):
        if value is not None:
            where.append(f"{column} = ?")
            values.append(value)

    offering_conditions = ["po.paper_id = p.id"]
    for column, value in (
        ("b.code", filters.branch),
        ("o.academic_year", filters.academic_year),
        ("o.semester", filters.semester),
    ):
        if value is not None:
            offering_conditions.append(f"{column} = ?")
            values.append(value)
    if len(offering_conditions) > 1:
        where.append(f"EXISTS (SELECT 1 {OFFERINGS} WHERE {' AND '.join(offering_conditions)})")

    if filters.q:
        for term in paper_search_terms(filters.q):
            where.append("""(
                instr(lower(s.name), lower(?)) > 0
                OR instr(lower(s.code), lower(?)) > 0
                OR EXISTS (
                    SELECT 1 FROM subject_aliases a
                    WHERE a.subject_id = s.id AND instr(lower(a.name), lower(?)) > 0
                )
            )""")
            values.extend((term, term, term))
    return " WHERE " + " AND ".join(where), values


def public_url(value: str | None) -> str | None:
    if not value or any(character.isspace() or ord(character) < 32 for character in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme == "https" and parsed.hostname and parsed.username is None and "\\" not in value:
            return value
    except ValueError:
        pass
    return None


def is_syllabus_url(value: str | None) -> bool:
    if not public_url(value):
        return False
    path = unquote(urlsplit(value).path).casefold()
    return bool(re.search(r"syllab(?:us|i)|course[-_ ]*structure|academic[-_ ]*regulations", path))


def with_offerings_and_sources(connection, rows):
    papers = {row["id"]: dict(row, offerings=[], sources=[]) for row in rows}
    if not papers:
        return []
    placeholders = ", ".join("?" for _ in papers)
    offerings = connection.execute(f"""
        SELECT po.paper_id, b.name AS branch, b.code AS branch_code, o.academic_year, o.semester
        {OFFERINGS}
        WHERE po.paper_id IN ({placeholders})
        ORDER BY b.code, o.semester, o.academic_year
    """, tuple(papers))
    for row in offerings:
        offering = dict(row)
        papers[offering.pop("paper_id")]["offerings"].append(offering)

    sources = connection.execute(f"""
        SELECT ps.paper_id, src.name, src.source_kind AS kind, ps.publication_date,
               NULLIF(ps.source_page, 0) AS source_page,
               ps.collected_at,
               CASE WHEN ps.link_allowed = 1 AND NOT {SYLLABUS_LINK} THEN ps.original_url END AS original_url
        FROM paper_sources ps JOIN sources src ON src.id = ps.source_id
        WHERE ps.paper_id IN ({placeholders}) AND ps.verification_status = 'verified'
        ORDER BY CASE src.source_kind WHEN 'official' THEN 0 WHEN 'manual' THEN 1 ELSE 2 END, ps.id
    """, tuple(papers))
    for row in sources:
        source = dict(row)
        source["original_url"] = public_url(source["original_url"])
        papers[source.pop("paper_id")]["sources"].append(source)
    return list(papers.values())


def list_papers(connection, filters: PaperFilters):
    conditions, values = paper_conditions(filters)
    scope = PAPER_SCOPE + conditions
    total = connection.execute("SELECT COUNT(*) " + scope, values).fetchone()[0]
    direction = "DESC" if filters.sort == "latest" else "ASC"
    rows = connection.execute(
        PAPER_COLUMNS + scope + f"""
            ORDER BY p.exam_year IS NULL, p.exam_year {direction},
                     p.exam_month IS NULL, p.exam_month {direction}, p.id {direction}
            LIMIT ? OFFSET ?
        """,
        [*values, filters.page_size, (filters.page - 1) * filters.page_size],
    )
    return with_offerings_and_sources(connection, rows), total


def get_paper(connection, paper_id: int):
    rows = connection.execute(
        PAPER_COLUMNS + PAPER_SCOPE + f" WHERE p.id = ? AND {PUBLIC_PAPER}",
        (paper_id,),
    )
    return next(iter(with_offerings_and_sources(connection, rows)), None)


def recent_papers(connection):
    rows = connection.execute(PAPER_COLUMNS + PAPER_SCOPE + f"""
        WHERE {PUBLIC_PAPER}
        ORDER BY p.added_at DESC, p.id DESC LIMIT 10
    """)
    return with_offerings_and_sources(connection, rows)


def mapped_reference_papers(connection, query, university, regulation):
    rows = connection.execute(PAPER_COLUMNS + PAPER_SCOPE + f"""
        WHERE p.verification_status = 'verified' AND {OFFICIAL_PAPER_LINK} AND EXISTS (
            SELECT 1 FROM subject_mappings m
            JOIN subjects own ON own.id = CASE WHEN m.left_subject_id = s.id
                THEN m.right_subject_id ELSE m.left_subject_id END
            JOIN universities own_u ON own_u.id = own.university_id
            LEFT JOIN regulations own_r ON own_r.id = own.regulation_id
            WHERE (m.left_subject_id = s.id OR m.right_subject_id = s.id)
              AND m.verification_status = 'verified' AND own_u.code = ? AND own_u.id != u.id
              AND (? IS NULL OR own_r.code = ?)
              AND (? = own.code OR ? = own.name OR EXISTS (
                  SELECT 1 FROM subject_aliases a WHERE a.subject_id = own.id AND a.name = ?
              ))
        )
        ORDER BY p.exam_year DESC, p.exam_month DESC, p.id DESC LIMIT 6
    """, (university, regulation, regulation, query, query, query))
    return with_offerings_and_sources(connection, rows)


def same_title_practice_papers(connection, query, regulation, branch, semester):
    courses = """
        WITH matching_titles AS (
            SELECT DISTINCT paper_title(name) AS title FROM curriculum_courses
            WHERE (code = upper(?) OR paper_title(name) = paper_title(?))
              AND (? IS NULL OR regulation = ?)
              AND (? IS NULL OR branch = ?)
              AND (? IS NULL OR semester = ?)
        )
    """
    rows = connection.execute(courses + PAPER_COLUMNS + PAPER_SCOPE + f"""
        WHERE {PRACTICE_PAPER}
          AND paper_title(s.name) = (SELECT min(title) FROM matching_titles HAVING count(*) = 1)
        ORDER BY p.exam_year DESC, p.exam_month DESC, p.id DESC LIMIT 6
    """, (query, query, regulation, regulation, branch, branch, semester, semester))
    return with_offerings_and_sources(connection, rows)


def approved_file(connection, paper_id: int, *, download: bool):
    permission = "download_allowed" if download else "view_allowed"
    return connection.execute(f"""
        SELECT f.sha256 FROM papers p JOIN pdf_files f ON f.id = p.file_id
        WHERE p.id = ? AND p.verification_status = 'verified'
        AND EXISTS (SELECT 1 FROM paper_sources ps WHERE ps.paper_id = p.id
                    AND ps.verification_status = 'verified' AND ps.storage_allowed = 1
                    AND ps.{permission} = 1)
    """, (paper_id,)).fetchone()


# B.Tech programmes listed at https://annamacharyauniversity.edu.in/programs-at-au/
AU_BRANCHES = {
    "CE": "Civil Engineering",
    "EEE": "Electrical and Electronics Engineering",
    "ME": "Mechanical Engineering",
    "ECE": "Electronics and Communication Engineering",
    "CSE": "Computer Science and Engineering",
    "CSE-AIML": "Computer Science and Engineering (AI and ML)",
    "CSE-AI": "Computer Science and Engineering (AI)",
    "CSE-DS": "Computer Science and Engineering (Data Science)",
    "CSE-IOT-CS-BT": "CSE (IoT, Cyber Security and Blockchain Technology)",
    "AI-DS": "Artificial Intelligence and Data Science",
    "AIML": "Artificial Intelligence and Machine Learning",
}


def catalog_filters(connection):
    scope = PAPER_SCOPE + " WHERE p.verification_status = 'verified'"
    queries = {
        "university": ("u.code", "u.name", scope),
        "branch": ("b.code", "b.name", OFFERINGS + " JOIN papers p ON p.id = po.paper_id WHERE p.verification_status = 'verified'"),
        "regulation": ("r.code", "r.code", scope),
        "exam_year": ("p.exam_year", "p.exam_year", scope),
    }
    options = {
        name: [dict(row) for row in connection.execute(
            f"SELECT DISTINCT {value} AS value, {label} AS label {source}"
            f" AND {value} IS NOT NULL ORDER BY label" + (" DESC" if name == "exam_year" else "")
        )]
        for name, (value, label, source) in queries.items()
    }
    choices = {name: {item["value"]: item["label"] for item in group} for name, group in options.items()}
    choices["university"].setdefault("AU", "Annamacharya University")
    for code, label in AU_BRANCHES.items():
        choices["branch"].setdefault(code, label)
    for row in connection.execute("SELECT DISTINCT regulation FROM curriculum_courses"):
        choices["regulation"].setdefault(row["regulation"], row["regulation"])
    discovered = connection.execute("""
        SELECT DISTINCT u.code, u.name, c.metadata_json
        FROM source_candidates c JOIN sources s ON s.id = c.source_id
        JOIN universities u ON u.id = s.university_id
        WHERE s.source_kind = 'official'
    """)
    for row in discovered:
        choices["university"].setdefault(row["code"], row["name"])
        metadata = json.loads(row["metadata_json"])
        for name in ("branch", "regulation", "exam_year"):
            value = metadata.get(name)
            if value:
                choices[name].setdefault(value, value)
    return {
        name: [{"value": value, "label": label} for value, label in sorted(
            group.items(), key=lambda item: str(item[1]).casefold(), reverse=name == "exam_year"
        )]
        for name, group in choices.items()
    }
