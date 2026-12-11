CREATE TABLE paper_sources_with_pages (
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
    view_allowed INTEGER NOT NULL DEFAULT 0 CHECK (view_allowed IN (0, 1)),
    source_page INTEGER NOT NULL DEFAULT 0 CHECK (source_page BETWEEN 0 AND 10000),
    UNIQUE (source_id, original_url, source_page)
);

INSERT INTO paper_sources_with_pages (
    id, paper_id, source_id, original_url, publication_date, collected_at, verification_status,
    link_allowed, storage_allowed, analysis_allowed, download_allowed, permission_notes,
    etag, last_modified, view_allowed
)
SELECT id, paper_id, source_id, original_url, publication_date, collected_at, verification_status,
       link_allowed, storage_allowed, analysis_allowed, download_allowed, permission_notes,
       etag, last_modified, view_allowed
FROM paper_sources;

DROP TABLE paper_sources;
ALTER TABLE paper_sources_with_pages RENAME TO paper_sources;
CREATE INDEX paper_sources_paper ON paper_sources(paper_id, verification_status);
