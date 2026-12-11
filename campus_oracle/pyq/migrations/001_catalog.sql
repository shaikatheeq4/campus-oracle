CREATE TABLE universities (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name TEXT NOT NULL
);

CREATE TABLE branches (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name TEXT NOT NULL
);

CREATE TABLE regulations (
    id INTEGER PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities(id),
    degree TEXT NOT NULL COLLATE NOCASE,
    code TEXT NOT NULL COLLATE NOCASE,
    UNIQUE (university_id, degree, code),
    UNIQUE (id, university_id, degree)
);

CREATE TABLE subjects (
    id INTEGER PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities(id),
    degree TEXT NOT NULL COLLATE NOCASE,
    regulation_id INTEGER,
    name TEXT NOT NULL COLLATE NOCASE,
    code TEXT COLLATE NOCASE,
    FOREIGN KEY (regulation_id, university_id, degree)
        REFERENCES regulations(id, university_id, degree)
);

CREATE INDEX subjects_scope ON subjects(university_id, degree, regulation_id);
CREATE INDEX subjects_code ON subjects(code);

CREATE TABLE subject_aliases (
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    name TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (subject_id, name)
);

CREATE TABLE subject_offerings (
    id INTEGER PRIMARY KEY,
    subject_id INTEGER NOT NULL REFERENCES subjects(id),
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    academic_year INTEGER CHECK (academic_year BETWEEN 1 AND 4),
    semester INTEGER CHECK (semester BETWEEN 1 AND 8),
    CHECK (academic_year IS NULL OR semester IS NULL OR academic_year = (semester + 1) / 2),
    UNIQUE (id, subject_id)
);

CREATE UNIQUE INDEX subject_offerings_identity ON subject_offerings(
    subject_id, branch_id, COALESCE(academic_year, 0), COALESCE(semester, 0)
);
CREATE INDEX subject_offerings_branch ON subject_offerings(branch_id, semester, academic_year);

CREATE TABLE subject_mappings (
    left_subject_id INTEGER NOT NULL REFERENCES subjects(id),
    right_subject_id INTEGER NOT NULL REFERENCES subjects(id),
    relationship TEXT NOT NULL CHECK (relationship IN ('exact', 'partial')),
    confidence REAL CHECK (confidence BETWEEN 0 AND 1),
    verification_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (verification_status IN ('pending', 'verified', 'rejected')),
    evidence_notes TEXT,
    reviewed_at TEXT,
    PRIMARY KEY (left_subject_id, right_subject_id),
    CHECK (left_subject_id < right_subject_id)
);

CREATE TABLE pdf_files (
    id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    storage_key TEXT NOT NULL UNIQUE,
    byte_count INTEGER NOT NULL CHECK (byte_count > 0),
    page_count INTEGER CHECK (page_count > 0)
);

CREATE TABLE papers (
    id INTEGER PRIMARY KEY,
    subject_id INTEGER NOT NULL REFERENCES subjects(id),
    file_id INTEGER REFERENCES pdf_files(id),
    exam_year INTEGER CHECK (exam_year BETWEEN 1900 AND 2100),
    exam_month INTEGER CHECK (exam_month BETWEEN 1 AND 12),
    exam_session TEXT,
    exam_type TEXT CHECK (exam_type IN ('regular', 'supplementary')),
    paper_code TEXT COLLATE NOCASE,
    paper_set TEXT COLLATE NOCASE,
    maximum_marks REAL CHECK (maximum_marks > 0),
    duration_minutes INTEGER CHECK (duration_minutes > 0),
    verification_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (verification_status IN ('pending', 'verified', 'rejected')),
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (id, subject_id)
);

CREATE INDEX papers_catalog ON papers(verification_status, exam_year, exam_month, id);
CREATE INDEX papers_identity ON papers(subject_id, exam_year, exam_month, exam_type, paper_code, paper_set);
CREATE INDEX papers_file ON papers(file_id);

CREATE TABLE paper_offerings (
    paper_id INTEGER NOT NULL,
    subject_id INTEGER NOT NULL,
    offering_id INTEGER NOT NULL,
    PRIMARY KEY (paper_id, offering_id),
    FOREIGN KEY (paper_id, subject_id) REFERENCES papers(id, subject_id) ON DELETE CASCADE,
    FOREIGN KEY (offering_id, subject_id) REFERENCES subject_offerings(id, subject_id)
);

CREATE TABLE sources (
    id INTEGER PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities(id),
    name TEXT NOT NULL,
    source_kind TEXT NOT NULL CHECK (source_kind IN ('official', 'third_party', 'manual')),
    base_url TEXT,
    adapter TEXT,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1))
);

CREATE TABLE paper_sources (
    id INTEGER PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    original_url TEXT,
    publication_date TEXT,
    collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    verification_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (verification_status IN ('pending', 'verified', 'rejected')),
    link_allowed INTEGER NOT NULL DEFAULT 0 CHECK (link_allowed IN (0, 1)),
    storage_allowed INTEGER NOT NULL DEFAULT 0 CHECK (storage_allowed IN (0, 1)),
    analysis_allowed INTEGER NOT NULL DEFAULT 0 CHECK (analysis_allowed IN (0, 1)),
    download_allowed INTEGER NOT NULL DEFAULT 0 CHECK (download_allowed IN (0, 1)),
    permission_notes TEXT,
    etag TEXT,
    last_modified TEXT,
    UNIQUE (source_id, original_url)
);

CREATE INDEX paper_sources_paper ON paper_sources(paper_id, verification_status);

CREATE TABLE questions (
    id INTEGER PRIMARY KEY,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    question_number TEXT,
    text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    marks REAL CHECK (marks > 0),
    answer_type TEXT CHECK (answer_type IN ('short', 'long')),
    page_start INTEGER NOT NULL CHECK (page_start >= 1),
    page_end INTEGER NOT NULL CHECK (page_end >= page_start),
    unit_number INTEGER CHECK (unit_number >= 1),
    syllabus_url TEXT,
    syllabus_page INTEGER CHECK (syllabus_page >= 1),
    UNIQUE (paper_id, ordinal)
);

CREATE INDEX questions_repeat ON questions(normalized_text);

CREATE TABLE ingestion_runs (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'succeeded', 'partial', 'failed'))
);

CREATE INDEX ingestion_runs_source ON ingestion_runs(source_id, started_at);

CREATE TABLE ingestion_events (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES ingestion_runs(id) ON DELETE CASCADE,
    original_url TEXT,
    stage TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('succeeded', 'skipped', 'failed')),
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX ingestion_events_run ON ingestion_events(run_id);
