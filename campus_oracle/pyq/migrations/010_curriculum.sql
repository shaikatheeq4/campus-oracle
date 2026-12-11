CREATE TABLE curriculum_courses (
    branch TEXT NOT NULL COLLATE NOCASE,
    regulation TEXT NOT NULL COLLATE NOCASE,
    semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
    code TEXT NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_page INTEGER NOT NULL CHECK (source_page > 0),
    PRIMARY KEY (branch, regulation, semester, code)
);

CREATE INDEX curriculum_course_code ON curriculum_courses(code);
