"""Read course codes, names, and terms from reviewed curriculum table pages."""

import re
from dataclasses import dataclass

ROMAN = {word: number for number, word in enumerate("i ii iii iv v vi vii viii".split(), 1)}
TERM_HEADING = re.compile(
    r"^[ \t]*(?:b\.tech\.?[ \t]+)?(?:"
    r"(?P<year>iv|iii|ii|i)[ \t]+year[ \t]+(?:b\. tech\.,[ \t]+)?(?P<term>ii|i)[ \t]+semester"
    r"|semester[ \t]+(?P<after>[iv]{1,4}|[1-8])"
    r"|(?P<before>[iv]{1,4}|[1-8])[ \t]+semester)"
    r"(?:[ \t]+\([^\r\n]+\))?[ \t]*\r?$",
    re.I | re.M,
)
COURSE_CODE = re.compile(r"\b(?:(?:19|20|24|26)A[A-Z0-9]{3,7}[A-Z]|7G[A-Z0-9]{3})\b")
NUMBER = r"(?:\d+(?:\.\d+)?|--?|–)"
HOURS_AND_CREDITS = re.compile(rf"(?<!\S){NUMBER}(?:\s+{NUMBER}){{2,3}}(?!\S)")
TABLE_END = re.compile(r"^[ \t]*(?:total[ \t]+(?:credits|\d)|category[ \t]+credits|courses offered to other departments)\b",
                       re.I | re.M)
NEXT_ROW = re.compile(r"\s+\d+\s+(?:[A-Z]{2,8}(?:-[IV]+)?\s*)?$")
NUMBERED_TITLE = re.compile(r"^[ \t]*\d+\.[ \t]+(.+)$", re.M)


@dataclass(frozen=True)
class CourseRow:
    semester: int
    code: str
    name: str
    credits: float | None


def parse_rows(text, semester):
    end = TABLE_END.search(text)
    text = text[:end.start()] if end else text
    matches = list(COURSE_CODE.finditer(text))
    pending = []
    for i, code in enumerate(matches):
        fragment = text[code.end():matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        if not fragment.strip():
            pending.append(code[0])
            continue
        hours = HOURS_AND_CREDITS.search(fragment)
        title = fragment[:hours.start()] if hours else NEXT_ROW.sub("", fragment)
        if pending:
            names = [" ".join(item.split()) for item in NUMBERED_TITLE.findall(title)]
            codes = [*pending, code[0]]
            pending.clear()
            if len(names) == len(codes):
                for grouped_code, name in zip(codes, names):
                    yield CourseRow(semester, grouped_code, name, None)
            continue
        title = " ".join(title.split()).strip(" ;")
        if not title or len(title) > 140 or not any(character.isalpha() for character in title):
            continue
        value = hours[0].split()[-1] if hours else None
        yield CourseRow(semester, code[0], title, float(value) if value and value not in {"-", "--", "–"} else None)


def parse_course_page(text, *, semester=None, table_order=()):
    if semester is not None:
        return list(parse_rows(text, semester))
    if table_order:
        # Some PDFs extract two physical columns in reverse order. Record the reviewed order.
        fragments = re.split(r"^[ \t]*total[ \t]+credits[^\r\n]*", text, flags=re.I | re.M)
        tables = [part for part in fragments if COURSE_CODE.search(part)]
        if len(tables) != len(table_order):
            raise ValueError("The reviewed course tables could not be separated.")
        return [row for term, table in zip(table_order, tables) for row in parse_rows(table, term)]
    headings = list(TERM_HEADING.finditer(text))
    result = []
    for i, heading in enumerate(headings):
        if heading["year"]:
            number = 2 * (ROMAN[heading["year"].lower()] - 1) + ROMAN[heading["term"].lower()]
        else:
            label = (heading["after"] or heading["before"]).lower()
            number = int(label) if label.isdigit() else ROMAN[label]
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        result.extend(parse_rows(text[heading.end():end], number))
    return result
