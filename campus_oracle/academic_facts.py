"""Direct answers for narrowly scoped, verified academic rules and tables."""

import re

from campus_oracle.curriculum import parse_course_page


def matching_page(pages, topic, regulation=None):
    return next((page for page in pages if topic in page.get("metadata", {}).get("evidence_topics", ())
                 and (regulation is None or page["metadata"].get("regulation") == regulation)), None)


def promotion(pages):
    for regulation, pattern, answer in (
        ("AU24", r"ii\) A student will be promoted from II to III year.*?up to III semester\.",
         "AU24 B.Tech requires 40% of the credits from subjects studied through Semester 3. Round a fractional requirement down."),
        ("R20", r"13\.2 A student admitted in 4 year B\. Tech programme.*?II year I and II-Semesters examinations conducted till that time\.",
         "R20 four-year B.Tech requires 50% of credits from exams held through Semester 4."),
    ):
        page = matching_page(pages, "promotion", regulation)
        rule = re.search(pattern, page["text"], re.I | re.S) if page else None
        if rule:
            yield answer, page, rule[0]
            if regulation == "R20":
                lateral = re.search(r"A student admitted in 3 year B\.\s*Tech programme, shall be promoted"
                                    r" from 4th to 5th Semester.*?conducted till that time\.", page["text"], re.I | re.S)
                if lateral:
                    yield "For R20 lateral entry, the 50% is based on second-year exams held by then.", page, lateral[0]


def ece_comparison(pages):
    tables = []
    for regulation in ("R19", "R20"):
        page = matching_page(pages, "ece-semester-four", regulation)
        if not page:
            return []
        courses = [row for row in parse_course_page(page["text"]) if row.semester == 4]
        if len(courses) != 10 or sum(row.credits or 0 for row in courses) != 21.5:
            return []
        labels = ", ".join(f"{row.name} ({(row.credits or 0):g})" for row in courses)
        tables.append((f"{regulation} ECE Semester 4 totals 21.5 credits. {labels}.", page, page["text"].strip()))
    return tables


def scholarship_overview(pages):
    excerpts = {}
    for page in pages:
        if "scholarships" not in page.get("metadata", {}).get("evidence_topics", ()):
            continue
        for label, pattern in (
            ("process", r"b\) The Fellowship/Assistantship/Scholarships.*?(?=d\) The award)"),
            ("schemes", r"University may announce scholarship schemes.*?(?=f\)\s+Gold Medals)"),
        ):
            if match := re.search(pattern, page["text"], re.S):
                excerpts[label] = page, match[0].strip()
    if excerpts.keys() >= {"process", "schemes"}:
        return [
            ("Ordinance No. 5 allows the university to offer undergraduate and postgraduate scholarships. "
             "The Board of Management decides the amounts, duration, and conditions. Current scholarship names and "
             "any fee reimbursement scheme need confirmation in a current prospectus or award notice.", *excerpts["schemes"]),
            ("Eligible students may receive a scholarship at admission or through an application notice when the policy requires it. "
             "The Registrar proposes the award and the Vice-Chancellor approves it.", *excerpts["process"]),
        ]
    return []


def verified_academic_facts(pages, question):
    query = " ".join(re.findall(r"[^\W_]+", question.casefold()))
    if "promot" in query and re.search(r"\b(?:2nd|second|ii)\b.{0,30}\b(?:3rd|third|iii)\b", query):
        return list(promotion(pages))
    if ("compare" in query and "ece" in query and "r19" in query and "r20" in query
            and re.search(r"\bsemester (?:iv|4)\b", query)):
        return ece_comparison(pages)
    if re.search(r"\bwhat (?:scholarships?|financial aid)\b", query) and not re.search(
            r"\b(?:202\d|deadline|last date|how much|state government)\b", query):
        return scholarship_overview(pages)
    if (all(word in query.split() for word in ("regular", "supplementary"))
            and "exam" in query and "fee" in query
            and not re.search(r"\b(?:current|newest|latest|today|now|deadline|202[0-57-9])\b", query)):
        page = matching_page(pages, "exam-fees", "AU24")
        if page and all(amount in page["text"] for amount in ("₹ 3000", "₹ 700", "Rs. 36")):
            return [("In the revised AU24 B.Tech notice for November–December 2026, regular exams cost ₹3,000 "
                     "plus ₹236 in ERP charges per semester. Supplementary exams cost ₹700 per theory or practical subject. "
                     "Check the notice for your own exam session before paying.", page, page["text"].strip())]
    if (re.search(r"\b(?:revaluation|recounting)\b", query) and "apply" in query
            and not re.search(r"\b(?:fee amount|how much|current|latest|202\d|challenge valuation)\b", query)):
        page = matching_page(pages, "revaluation", "AU24")
        rule = re.search(r"Revaluation / Recounting:.*?(?=Challenge valuation:)", page["text"], re.S) if page else None
        if rule and "expiry of 15 days" in rule[0]:
            return [("Under AU24 B.Tech, fill out the prescribed form and submit it with the required fee to the "
                     "Controller of Examinations within 15 days, excluding the result declaration date. This applies "
                     "to theory papers. If marks change, the university issues a revised marks memo. If they stay the "
                     "same, it informs the student by notice.", page, rule[0].strip())]
    if re.search(r"\bmid\s*term\b.*\bend\s*semester\b", query):
        internal = next((p for p in pages if p.get("metadata", {}).get("regulation") == "AU24"
                         and "5 x 1 = 5 Marks" in p["text"] and "scaled to 25 marks" in p["text"]), None)
        end = next((p for p in pages if p.get("metadata", {}).get("regulation") == "AU24"
                    and "5 x 2 = 10 Marks" in p["text"] and "5 x 10 = 50 Marks" in p["text"]), None)
        if internal and end:
            return [
                ("AU24 B.Tech theory midterms last 2 hours. Part A is 5 marks and Part B is scaled to 25. "
                 "Midterms contribute 30 of the 40 internal marks. Assignments contribute the other 10.",
                 internal, internal["text"].strip()),
                ("The AU24 B.Tech theory end-semester exam lasts 3 hours and has 60 marks. Compulsory Part A "
                 "has five 2-mark questions. Part B has five 10-mark questions with internal choice.",
                 end, end["text"].split("8.2.2", 1)[0].strip()),
            ]
    return []
