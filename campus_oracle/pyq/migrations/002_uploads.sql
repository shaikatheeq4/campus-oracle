CREATE TABLE paper_uploads (
    id INTEGER PRIMARY KEY,
    file_id INTEGER NOT NULL UNIQUE REFERENCES pdf_files(id),
    paper_id INTEGER UNIQUE REFERENCES papers(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TEXT,
    CHECK ((status = 'approved') = (paper_id IS NOT NULL))
);

CREATE INDEX paper_uploads_review_queue ON paper_uploads(status, id);
