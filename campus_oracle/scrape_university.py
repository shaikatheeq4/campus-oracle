"""Catalog official university PDF links and ingest a bounded academic batch."""

import argparse
import hashlib
import re
import time
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from pypdf.errors import PyPdfError

from campus_oracle.ingest import extract_pages, write_json
from campus_oracle.search import REGULATION_CODE, regulation_key

HOST = "annamacharyauniversity.edu.in"
BASE_URL = f"https://{HOST}/"
AITS_URL = "https://aitsrajampet.ac.in/"
USER_AGENT = "CampusOracle/1.0 (public academic documents)"
LISTINGS = {
    "academic-regulation": "academic-regulations/",
    "syllabus": "courses/electronics-communication-engineering-academic-syllabus/",
    "exam-notice": "courses/examinations-notifications/",
}
CATALOG = Path("data/processed/annamacharya-catalog.json")
CORPUS = Path("data/processed/annamacharya.json")
RAW = Path("data/raw/annamacharya")
HTML_LIMIT = 4 * 1024 * 1024
PDF_LIMIT = 25 * 1024 * 1024


def is_university_url(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc.casefold() == HOST


class UniversityRedirects(HTTPRedirectHandler):
    def __init__(self, allowed):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.allowed(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UniversitySite:
    def __init__(self, base_url=BASE_URL):
        if base_url not in {BASE_URL, AITS_URL}:
            raise ValueError("Choose an Annamacharya or AITS Rajampet official site.")
        self.host = urlsplit(base_url).netloc
        self.robots = RobotFileParser()
        self.last_request = 0
        self.opener = build_opener(UniversityRedirects(self.check_url))
        robots_url = urljoin(base_url, "robots.txt")
        try:
            contents = self.fetch(robots_url, HTML_LIMIT)
        except HTTPError as error:
            if error.code not in (404, 410):
                raise
        else:
            self.robots.parse(contents.decode("utf-8-sig").splitlines())

    def check_url(self, url):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc.casefold() != self.host:
            raise ValueError(f"URL is outside the university HTTPS site: {url}")
        if self.robots.mtime() and not self.robots.can_fetch(USER_AGENT, url):
            raise ValueError(f"Blocked by the university's robots.txt: {url}")

    def fetch(self, url, byte_limit):
        self.check_url(url)
        delay = max(1, self.robots.crawl_delay(USER_AGENT) or 0)
        time.sleep(max(0, delay - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with self.opener.open(request, timeout=45) as response:
            contents = response.read(byte_limit + 1)
        if len(contents) > byte_limit:
            raise ValueError(f"Response exceeds the size limit: {url}")
        return contents


class ContentLinks(HTMLParser):
    """Read named anchors inside the university theme's main content div."""

    def __init__(self):
        super().__init__()
        self.div_depth = 0
        self.href = None
        self.anchor_text = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "div" and (self.div_depth or attributes.get("id") == "content"):
            self.div_depth += 1
        if self.div_depth and tag == "a":
            self.href = attributes.get("href")
            self.anchor_text = []

    def handle_data(self, data):
        if self.href:
            self.anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((" ".join("".join(self.anchor_text).split()), self.href))
            self.href = None
        if tag == "div" and self.div_depth:
            self.div_depth -= 1


def discover(site):
    documents = {}
    for kind, path in LISTINGS.items():
        listing = urljoin(BASE_URL, path)
        parser = ContentLinks()
        parser.feed(site.fetch(listing, HTML_LIMIT).decode("utf-8-sig"))
        count = 0
        for title, href in parser.links:
            url = urldefrag(urljoin(listing, href)).url
            if not title or not is_university_url(url) or not urlsplit(url).path.lower().endswith(".pdf"):
                continue
            if kind == "exam-notice" and re.search(r"\bresults?\b|\bhall tickets?\b", title, re.I):
                continue
            count += 1
            codes = {regulation_key(code).upper() for code in REGULATION_CODE.findall(title)}
            document = {"title": title, "official_url": url, "listing_url": listing, "document_type": kind}
            if len(codes) == 1:
                document["regulation"] = codes.pop()
            documents.setdefault(url, document)
        if not count:
            raise ValueError(f"No public PDF links were found in the listing content: {listing}")
    return list(documents.values())


def download_pdf(site, url):
    filename = unquote(PurePosixPath(urlsplit(url).path).name)
    filename = re.sub(r"[^\w. -]", "_", filename).strip(" .")
    prefix = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    path = RAW / f"{prefix}-{Path(filename).stem[:100]}.pdf"
    contents = site.fetch(url, PDF_LIMIT)
    if not contents.startswith(b"%PDF-"):
        raise ValueError(f"Expected a PDF response: {url}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)
    return path, hashlib.sha256(contents).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", type=int, choices=range(6), default=0, metavar="0–5")
    parser.add_argument("--regulation", help="download documents whose listing shows this regulation")
    parser.add_argument("--contains", help="download documents with this phrase in their title")
    args = parser.parse_args()
    try:
        site = UniversitySite()
        catalog = discover(site)
        write_json(CATALOG, catalog)
        print(f"Cataloged {len(catalog)} university PDF links in {CATALOG.as_posix()}.")
        if not args.download:
            return

        selected = [
            document for document in catalog
            if document["document_type"] != "exam-notice"
            and (not args.regulation or regulation_key(document.get("regulation", "")) == regulation_key(args.regulation))
            and (not args.contains or args.contains.casefold() in document["title"].casefold())
        ][:args.download]
        if not selected:
            raise ValueError("No academic documents matched the download filters.")

        pages = []
        seen_content = set()
        for document in selected:
            path, digest = download_pdf(site, document["official_url"])
            if digest in seen_content:
                print(f"Skipped duplicate PDF: {document['title']}.")
                continue
            seen_content.add(digest)
            extracted, blank = extract_pages(path, document)
            if not extracted or len(blank) == len(extracted):
                print(f"Skipped {document['title']}: the PDF has no extractable text.")
                continue
            pages.extend(extracted)
            print(f"{document['title']}: {len(extracted)} pages ({len(blank)} without text).")
        if not pages:
            raise ValueError("No searchable text was found in the selected PDFs.")
        write_json(CORPUS, pages)
        print(f"Saved {len(pages)} pages to {CORPUS.as_posix()}.")
    except (OSError, ValueError, PyPdfError) as error:
        parser.exit(1, f"University scrape failed: {error}\n")


if __name__ == "__main__":
    main()
