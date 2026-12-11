"""Source adapters for public university question-paper catalogs."""

import re
import time
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
from urllib.robotparser import RobotFileParser

from campus_oracle.scrape_university import UniversityRedirects

USER_AGENT = "CampusOracle/1.0 (public academic documents)"
JNTUH_HOME = "https://studentservices.jntuh.ac.in/oss/syllabus.html?type=previousQPapers"
JNTUH_HOST = "studentservices.jntuh.ac.in"
PDF_PREFIX = "/oss/resources/files/previousQPapers/"


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.href = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.text = []

    def handle_data(self, data):
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((" ".join("".join(self.text).split()), self.href))
            self.href = None


@dataclass(frozen=True)
class Candidate:
    original_url: str
    listing_url: str
    subject: str
    regulation: str
    term: str
    branch: str
    exam_session: str
    exam_year: int | None

    def metadata(self):
        values = asdict(self)
        values.pop("original_url")
        values.pop("listing_url")
        return values


class JntuhSource:
    def __init__(self):
        self.robots = RobotFileParser()
        self.last_request = None
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()), UniversityRedirects(self.check_url))
        robots_url = f"https://{JNTUH_HOST}/robots.txt"
        try:
            content = self.fetch(robots_url, 512_000, "text/plain")
        except HTTPError as error:
            if error.code not in (404, 410):
                raise
        else:
            self.robots.parse(content.decode("utf-8-sig").splitlines())

    def check_url(self, url):
        parts = urlsplit(url)
        path = unquote(parts.path)
        if (parts.scheme != "https" or parts.netloc.casefold() != JNTUH_HOST
                or parts.fragment or "\\" in path or any(
                    part in {".", ".."} for part in path.split("/")
                ) or not (path in {"/robots.txt", "/oss/syllabus.html", "/oss/syllabus_action.html"}
                           or (path.startswith(PDF_PREFIX) and not parts.query and path.lower().endswith(".pdf")))):
            raise ValueError("URL is outside the supported JNTUH catalog.")
        if self.robots.mtime() and not self.robots.can_fetch(USER_AGENT, url):
            raise ValueError("The JNTUH robots.txt disallows this URL.")

    def fetch(self, url, max_size, media_type):
        self.check_url(url)
        delay = max(1, self.robots.crawl_delay(USER_AGENT) or 0, self.robots.crawl_delay("*") or 0)
        rate = self.robots.request_rate(USER_AGENT) or self.robots.request_rate("*")
        if rate and rate.requests:
            delay = max(delay, rate.seconds / rate.requests)
        for attempt in range(2):
            if self.last_request is not None:
                time.sleep(max(0, delay - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                with self.opener.open(Request(url, headers={"User-Agent": USER_AGENT}), timeout=12) as response:
                    if response.headers.get_content_type() != media_type:
                        raise ValueError(f"Expected {media_type}, received {response.headers.get_content_type()}.")
                    body = response.read(max_size + 1)
                    if len(body) > max_size:
                        raise ValueError("The source response exceeded the size limit.")
                    return body
            except HTTPError as error:
                if error.code not in (502, 503, 504) or attempt or error.headers.get("Retry-After"):
                    raise
            except (URLError, TimeoutError):
                if attempt:
                    raise

    def links(self, url):
        parser = Anchors()
        parser.feed(self.fetch(url, 2 * 1024 * 1024, "text/html").decode("latin-1"))
        return parser.links

    def discover(self, regulation, term, branch, subject):
        url = JNTUH_HOME
        for index, label in enumerate(("B.Tech", regulation, term, branch, subject)):
            # Breadcrumbs repeat the selected labels. Follow only links to the next level.
            matches = [
                href for title, href in self.links(url)
                if title.casefold() == label.casefold()
                and urlsplit(href).path.rsplit("/", 1)[-1] == "syllabus_action.html"
                and f"l123={index}" in urlsplit(href).query.split("&")
            ]
            if not matches:
                raise ValueError(f"JNTUH catalog entry not found: {label}")
            url = urljoin(url, quote(matches[0], safe=":/%?&=+"))

        for _, href in self.links(url):
            absolute = urljoin(url, quote(href, safe=":/%?&=+"))
            path = urlsplit(absolute).path
            if not path.startswith(PDF_PREFIX) or not path.lower().endswith(".pdf"):
                continue
            self.check_url(absolute)
            session = unquote(path.rsplit("/", 1)[-1][:-4]).strip()
            years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", session))
            yield Candidate(absolute, url, subject, regulation, term, branch, session,
                            int(years.pop()) if len(years) == 1 else None)

    def download(self, candidate):
        return self.fetch(candidate.original_url, 25 * 1024 * 1024, "application/pdf")
