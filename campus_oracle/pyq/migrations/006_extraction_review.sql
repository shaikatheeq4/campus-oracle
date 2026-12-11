ALTER TABLE pdf_text_pages ADD COLUMN method TEXT NOT NULL DEFAULT 'embedded'
    CHECK (method IN ('embedded', 'ocr'));
