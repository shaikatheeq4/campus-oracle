ALTER TABLE papers ADD COLUMN community_upload INTEGER NOT NULL DEFAULT 0
    CHECK (community_upload IN (0, 1));
