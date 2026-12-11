ALTER TABLE papers ADD COLUMN solved INTEGER CHECK (solved IN (0, 1));

CREATE TABLE student_submissions (
    upload_id INTEGER PRIMARY KEY REFERENCES paper_uploads(id) ON DELETE CASCADE,
    metadata_json TEXT NOT NULL,
    submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE paper_requests (
    id INTEGER PRIMARY KEY,
    subject TEXT NOT NULL COLLATE NOCASE,
    university TEXT NOT NULL COLLATE NOCASE DEFAULT '',
    exam_year INTEGER NOT NULL DEFAULT 0,
    requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (subject, university, exam_year)
);

CREATE TABLE verified_subject_topics (
    subject_id INTEGER NOT NULL REFERENCES subjects(id),
    label TEXT NOT NULL COLLATE NOCASE,
    unit TEXT NOT NULL,
    syllabus_url TEXT NOT NULL,
    syllabus_page INTEGER NOT NULL CHECK (syllabus_page >= 1),
    PRIMARY KEY (subject_id, label)
);
