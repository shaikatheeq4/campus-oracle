CREATE TABLE source_candidates (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    original_url TEXT NOT NULL,
    listing_url TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    upload_id INTEGER REFERENCES paper_uploads(id),
    UNIQUE (source_id, original_url)
);

CREATE INDEX source_candidates_upload ON source_candidates(upload_id);
CREATE UNIQUE INDEX active_source_sync ON ingestion_runs(source_id) WHERE status = 'running';

CREATE TABLE pdf_text_pages (
    file_id INTEGER NOT NULL REFERENCES pdf_files(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    text TEXT NOT NULL,
    PRIMARY KEY (file_id, page_number)
);
