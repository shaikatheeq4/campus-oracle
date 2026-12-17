"""Find a complete course section in a syllabus with course-title headings."""

import re
from dataclasses import dataclass, field

COURSE_HEADING = re.compile(r"^[ \t]*Title of the Course[ \t]*:[ \t]*(.+)$", re.I | re.M)
UNIT_NUMBERS = {roman: number for number, roman in enumerate(("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"), 1)}
UNIT_NUMBERS.update({str(number): number for number in range(1, 11)})
UNIT_NUMBER = "|".join(UNIT_NUMBERS)
UNIT_HEADING = re.compile(rf"^[ \t]*unit[ \t]+(?P<number>{UNIT_NUMBER})\b[^\r\n]*", re.I | re.M)
UNIT_BOUNDARY = re.compile(
    rf"^[ \t]*(?:unit[ \t]+(?:{UNIT_NUMBER})\b|prescribed text|text books?|reference books?|course outcomes|co-po mapping|title of the course)",
    re.I | re.M,
)
UNIT_QUESTION = re.compile(
    r"(?:(?:what|which) topics (?:are )?(?:(?:covered|listed|included) )?in |"
    r"(?:show|list) (?:the )?topics in |what is (?:covered )?in )?"
    rf"unit (?P<number>{UNIT_NUMBER}) (?:of|for|in) (?P<title>.+?)"
    r"(?: (?:under|for) (?:regulation )?[a-z]{1,3}\d{2})?"
)
WHOLE_COURSE = re.compile(r"\b(?:full|complete|entire|whole)\b.*\bsyllabus\b")
REQUEST_PREFIX = re.compile(
    r"^(?:(?:please|can you|could you) )?(?:(?:give|show|provide|list)(?: me)? )?(?:the )?"
)
SEMESTERS = {
    "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8,
    **{str(number): number for number in range(3, 9)},
}
BRANCHES = {
    "cse": "CSE", "computer science and engineering": "CSE",
    "ece": "ECE", "electronics and communication engineering": "ECE",
}
SEMESTER_NUMBER = r"iii|iv|v|vi|vii|viii|[3-8]"
SEMESTER_PHRASE = rf"(?:semester (?P<after>{SEMESTER_NUMBER})|(?P<before>{SEMESTER_NUMBER}) semester)"
SEMESTER_HEADING_PHRASE = SEMESTER_PHRASE.replace(" ", r"[ \t]+")
CREDIT_QUESTION = re.compile(
    r"^(?:how many (?:total )?credits(?: are(?: there| listed)?)?|"
    r"what (?:is|are) (?:the )?(?:total credits|credit total)|(?:total )?credits)"
    r"(?: (?:for|in))? (?:b tech )?"
    rf"(?:(?P<branch>{'|'.join(BRANCHES)}) )?{SEMESTER_PHRASE}$"
)
SEMESTER_HEADING = re.compile(
    rf"^[ \t]*(?:b\.tech\.?[ \t]+)?{SEMESTER_HEADING_PHRASE}"
    r"(?:[ \t]+\([^\r\n]+\))?[ \t]*\r?$",
    re.I | re.M,
)
TOTAL_CREDITS = re.compile(r"^[ \t]*total[ \t]+credits[ \t]+(\d+(?:\.\d+)?)[ \t]*\r?$", re.I | re.M)


@dataclass
class Course:
    title: str
    pages: list[dict] = field(default_factory=list)


def normalize(text):
    normalized = " ".join(re.findall(r"[^\W_]+", text.casefold().replace("&", " and ")))
    return re.sub(
        r"\b(?:dbms|data ?base management systems?)\b",
        "database management systems",
        normalized,
    )


def requests_complete_syllabus(question):
    query = normalize(question)
    request = REQUEST_PREFIX.sub("", query, count=1)
    return bool(WHOLE_COURSE.search(query)) or request.startswith(("all units of ", "all units for "))


def course_sections(pages):
    sections = []
    active = None
    previous_source = None
    for page in pages:
        source = page["source_filename"]
        if source != previous_source:
            active = None
            previous_source = source
        heading = COURSE_HEADING.search(page["text"])
        if heading:
            active = Course(heading[1].strip())
            sections.append(active)
        if active is not None and page["text"].strip():
            active.pages.append(page)
    return sections


def named_unit_excerpt(pages, question):
    """Return a complete, explicitly bounded unit from a uniquely named course."""
    query = UNIT_QUESTION.fullmatch(normalize(question))
    if query is None:
        return None
    courses = [course for course in course_sections(pages) if normalize(course.title) == query["title"]]
    if len(courses) != 1:
        return None
    number = UNIT_NUMBERS[query["number"]]
    for page in courses[0].pages:
        text = page["text"]
        course_heading = COURSE_HEADING.search(text)
        for heading in UNIT_HEADING.finditer(text, course_heading.end() if course_heading else 0):
            if UNIT_NUMBERS[heading["number"].casefold()] != number:
                continue
            boundary = UNIT_BOUNDARY.search(text, heading.end())
            if boundary and (body := text[heading.end():boundary.start()].strip()):
                quote = text[heading.start():boundary.start()].strip()
                return page, heading[0].strip(), body, quote
    return None


def find_full_syllabus(pages, question):
    query = normalize(question)
    if "syllabus" not in query.split() and "all units" not in query:
        return None

    matches = []
    for course in course_sections(pages):
        title = normalize(course.title)
        if re.search(rf"\b{re.escape(title)}\b", query):
            matches.append((title, course))

    # The lab title contains the lecture title. Use the more specific match.
    matches = [
        (title, course)
        for title, course in matches
        if not any(
            title != other and re.search(rf"\b{re.escape(title)}\b", other)
            for other, _ in matches
        )
    ]
    if len(matches) != 1:
        return None

    title, course = matches[0]
    request = REQUEST_PREFIX.sub("", query, count=1)
    if WHOLE_COURSE.search(query) or request in {
        f"{title} syllabus",
        f"syllabus {title}",
        f"syllabus of {title}",
        f"syllabus for {title}",
        f"all units of {title}",
        f"all units for {title}",
    }:
        return course
    return None


def semester_credit_matches(pages, question):
    """Read explicitly printed semester totals from the indexed course tables."""
    query = CREDIT_QUESTION.fullmatch(normalize(question))
    if not query:
        return []
    wanted_semester = SEMESTERS[query["after"] or query["before"]]
    wanted_branch = BRANCHES.get(query["branch"])
    matches = {}
    for page in pages:
        metadata = page.get("metadata", {})
        if metadata.get("document_type") != "syllabus":
            continue
        listing_url = metadata.get("listing_url") or ""
        if "/computer-science-engineering-academic-syllabus/" in listing_url:
            branch = "CSE"
        elif "/electronics-communication-engineering-academic-syllabus/" in listing_url:
            branch = "ECE"
        else:
            continue
        if wanted_branch and branch != wanted_branch:
            continue
        text = page["text"]
        headings = list(SEMESTER_HEADING.finditer(text))
        for i, heading in enumerate(headings):
            semester = SEMESTERS[(heading["after"] or heading["before"]).casefold()]
            if semester != wanted_semester:
                continue
            end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
            total = TOTAL_CREDITS.search(text, heading.end(), end)
            # Course codes confirm the branch and term even when PDF columns are extracted out of order.
            if total and re.search(rf"\b\d{{2}}A{branch}{semester}[A-Z0-9]+\b", text[heading.end():total.start()]):
                key = (branch, float(total[1]))
                matches.setdefault(key, (branch, semester, total[1], page, text[heading.start():total.end()].strip()))
    return list(matches.values())


def course_code_locations(pages, code):
    row = re.compile(
        rf"^[ \t]*\d+[ \t]+[A-Z]+[ \t]+{re.escape(code)}[ \t]+(.+?)"
        r"[ \t]+\d+[ \t]+\d+[ \t]+\d+[ \t]+\d+(?:\.\d+)?[ \t]*\r?$",
        re.I | re.M,
    )
    locations = {}
    for page in pages:
        metadata = page.get("metadata", {})
        if "course-table" not in metadata.get("evidence_topics", ()) or not metadata.get("department"):
            continue
        text = page["text"]
        heading = SEMESTER_HEADING.search(text)
        if heading is None:
            continue
        match = row.search(text, heading.end())
        if match is None or SEMESTER_HEADING.search(text, heading.end(), match.start()):
            continue
        semester = SEMESTERS[(heading["after"] or heading["before"]).casefold()]
        key = (match[1], metadata["department"], semester, metadata.get("regulation"))
        locations.setdefault(key, (page, text[:match.end()].strip()))
    return locations


def course_detail_excerpt(pages, code, question):
    unit = re.search(r"\bunit\s+(\d{1,2})\b", question, re.I)
    references = re.search(r"\breference\s+(?:text\s*)?books?\b", question, re.I)
    if not (unit or references) or (unit and references):
        return None
    for page in pages:
        if "course-detail" not in page.get("metadata", {}).get("evidence_topics", ()):
            continue
        text = page["text"]
        if not re.search(rf"^[ \t]*course code[ \t:]+{re.escape(code)}\b", text, re.I | re.M):
            continue
        if unit:
            heading = re.search(rf"^[ \t]*unit[ \t]+{unit[1]}\b[^\r\n]*", text, re.I | re.M)
            next_heading = r"^[ \t]*(?:unit[ \t]+\d+\b|prescribed text|reference books)"
        else:
            heading = re.search(r"^[ \t]*reference books?[ \t]*:", text, re.I | re.M)
            next_heading = r"^[ \t]*(?:course outcomes|co-po mapping|title of the course)"
        if heading:
            end = re.compile(next_heading, re.I | re.M).search(text, heading.end())
            body = text[heading.end():end.start() if end else len(text)].strip()
            if body:
                return page, heading[0].strip(), body, text[heading.start():end.start() if end else len(text)].strip()
    return None
