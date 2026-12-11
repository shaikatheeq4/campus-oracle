CREATE TABLE pdf_ocr_attempts (
    file_id INTEGER NOT NULL REFERENCES pdf_files(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    error TEXT,
    attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (file_id, page_number)
);
