"""Read numbered questions and printed marks while keeping exact PDF pages."""

import re

NUMBERED = re.compile(r"^\s*(?:Q\s*)?(\d{1,2})(?:[.)]\s*\(?([a-z])\s*[.)]|[.)])\s*(.*)$", re.I)
LETTERED = re.compile(r"^\s*\(?([a-h])\s*[.)]\s+(.+)$", re.I)
UNIT = re.compile(r"^\s*unit\s*[-:]?\s*(\d+|[IVXl]+)\b", re.I)
SECTION = re.compile(r"^\s*part\s*(?:[-–:]\s*)?([AB])\b", re.I)
MARKS = re.compile(r"\s*\[(\d+(?:\.\d+)?(?:\s*\+\s*\d+(?:\.\d+)?)*)\]\s*$")
BOILERPLATE = re.compile(
    r"^\s*(?:answer (?:any|all)|all questions|page \d|figure\s+\d|(?:time|max\.?\s*marks|code no)[ :]"
    r"|jawaharlal nehru|jntuh used papers)\b", re.I,
)
ROMAN = dict(zip(("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"), range(1, 11)))


def normalize(value):
    return re.sub(r"\W+", " ", value.casefold()).strip()


def parse_questions(pages, topics=()):
    rows = []
    current = None
    parent = None
    unit = None
    answer_type = None
    indexed_topics = [(topic, normalize(topic["label"])) for topic in topics]

    for page, text in pages:
        for raw in text.splitlines():
            line = raw.strip()
            if not line or BOILERPLATE.match(line):
                continue
            section = SECTION.match(line)
            printed_unit = UNIT.match(line)
            if section or printed_unit:
                current = None
                if printed_unit:
                    # OCR often recognizes a Roman I as a lowercase l.
                    label = printed_unit[1].replace("l", "I").upper()
                    unit = int(label) if label.isdigit() and int(label) > 0 else ROMAN.get(label)
                if section:
                    unit = None
                    # Part A/B are layout labels. Their marks alone do not establish an answer type.
                    answer_type = None
                continue

            numbered = NUMBERED.match(line)
            lettered = LETTERED.match(line) if parent else None
            if numbered or lettered:
                if numbered:
                    parent, letter, line = numbered.groups()
                else:
                    letter, line = lettered.groups()
                current = {"number": parent + (letter or "").lower(), "lines": [],
                           "start": page, "end": page, "marks": None, "unit": unit,
                           "answer_type": answer_type}
                rows.append(current)
            if current is None:
                continue
            match = MARKS.search(line)
            if match:
                marks = [float(item) for item in match[1].split("+")]
                line = line[:match.start()].strip()
                if len(marks) == 1:
                    current["marks"] = marks[0] or None
                else:
                    siblings = [entry for entry in rows if entry["number"][:-1] == parent
                                and entry["number"][-1:].isalpha()]
                    if len(siblings) == len(marks):
                        for entry, value in zip(siblings, marks):
                            entry["marks"] = value or None
            if line:
                current["lines"].append(line)
            current["end"] = page

    for row in rows:
        text = " ".join(row.pop("lines")).strip()
        normalized = normalize(text)
        if len(normalized.split()) < 3:
            continue
        evidence = [topic for topic, term in indexed_topics if term and f" {term} " in f" {normalized} "]
        units = {topic["unit"].upper() for topic in evidence}
        source = evidence[0] if len(units) == 1 else None
        if source:
            label = source["unit"].upper()
            mapped_unit = int(label) if label.isdigit() and int(label) > 0 else ROMAN.get(label)
            if row["unit"] is None:
                row["unit"] = mapped_unit
            if mapped_unit != row["unit"] or mapped_unit is None:
                source = None
        marks = row["marks"]
        if marks is not None:
            row["answer_type"] = "short" if marks <= 3 else "long" if marks >= 8 else None
        yield dict(row, text=text, normalized=normalized,
                   syllabus_url=source["syllabus_url"] if source else None,
                   syllabus_page=source["syllabus_page"] if source else None)


def refresh(connection, paper_id):
    paper = connection.execute("SELECT subject_id, file_id FROM papers WHERE id = ?", (paper_id,)).fetchone()
    topics = connection.execute("""
        SELECT label, unit, syllabus_url, syllabus_page FROM verified_subject_topics WHERE subject_id = ?
    """, (paper["subject_id"],)).fetchall()
    pages = connection.execute("""
        SELECT page_number, text FROM pdf_text_pages WHERE file_id = ? ORDER BY page_number
    """, (paper["file_id"],))
    rows = list(parse_questions(pages, topics))
    connection.execute("DELETE FROM questions WHERE paper_id = ?", (paper_id,))
    connection.executemany("""
        INSERT INTO questions(paper_id, ordinal, question_number, text, normalized_text, marks, answer_type,
                              page_start, page_end, unit_number, syllabus_url, syllabus_page)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, ((paper_id, i, row["number"], row["text"], row["normalized"], row["marks"], row["answer_type"],
           row["start"], row["end"], row["unit"], row["syllabus_url"], row["syllabus_page"])
          for i, row in enumerate(rows, 1)))
    return len(rows)
