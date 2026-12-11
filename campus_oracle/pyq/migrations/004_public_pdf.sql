ALTER TABLE paper_sources ADD COLUMN view_allowed INTEGER NOT NULL DEFAULT 0
    CHECK (view_allowed IN (0, 1));
