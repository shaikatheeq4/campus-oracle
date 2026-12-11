"""Build a resumable index of public Annamacharya University pages and PDFs."""

import argparse
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit
from xml.etree import ElementTree

from pypdf.errors import PyPdfError

from campus_oracle.ingest import extract_pages, write_json
from campus_oracle.scrape_university import (
    BASE_URL, CORPUS, HTML_LIMIT, RAW, ContentLinks, UniversitySite, download_pdf, is_university_url,
)
from campus_oracle.search import REGULATION_CODE, regulation_key

SITE_CORPUS = Path("data/processed/annamacharya-website.json")
CRAWL_STATE = Path("data/processed/annamacharya-crawl-state.json")
CSE_LISTING = "courses/computer-science-engineering-academic-syllabus/"
SEEDS = (
    CSE_LISTING,
    "courses/examinations-examination-policy/",
    "courses/examinations-fee-payment/",
    "courses/course-structure-syllabus/",
    "academic-regulations/",
    "courses/examinations-notifications/",
    "courses/examinations-examination-schedules/",
    "courses/electronics-communication-engineering/",
    "university/",
    "academic-calendar/",
    "fee-structure/",
    "library/",
    "hostels/",
    "facilities/",
    "contact-us/",
    "",
)
SKIP_PATHS = re.compile(
    r"wp-admin|wp-login|wp-json|(?:^|[/_-])(?:login|logout|register|checkout|cart|tag|author|results?)"
    r"(?:[/_.-]|$)|student-certificate-verification|hall[-_ ]?tickets?",
    re.IGNORECASE,
)
BLOCKS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "tr", "br", "div", "section"}
HIDDEN = {"script", "style", "noscript", "nav", "header", "footer"}


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def public_link(href, parent):
    try:
        url = urldefrag(urljoin(parent, href)).url
        parts = urlsplit(url)
    except ValueError:
        return None
    if not is_university_url(url) or parts.query or SKIP_PATHS.search(parts.path):
        return None
    suffix = Path(parts.path.rstrip("/")).suffix.lower()
    if suffix and suffix not in {".pdf", ".htm", ".html"}:
        return None
    return url


class PublicContent(ContentLinks):
    """Extract visible text and links from the university's main content."""

    def __init__(self):
        super().__init__()
        self.text = []
        self.hidden_depth = 0
        self.title = ""
        self.published = ""

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("property") == "og:title":
            self.title = attributes.get("content") or ""
        if tag == "meta" and attributes.get("property") == "article:published_time":
            self.published = attributes.get("content") or ""
        if self.div_depth and tag in HIDDEN:
            self.hidden_depth += 1
        if self.div_depth and not self.hidden_depth and tag in BLOCKS:
            self.text.append("\n")
        if self.div_depth and not self.hidden_depth and tag in {"td", "th"}:
            self.text.append(" ")

    def handle_data(self, data):
        super().handle_data(data)
        if self.div_depth and not self.hidden_depth:
            self.text.append(data)

    def handle_endtag(self, tag):
        if self.hidden_depth and tag in HIDDEN:
            self.hidden_depth -= 1
        if self.div_depth and not self.hidden_depth and tag in BLOCKS:
            self.text.append("\n")
        super().handle_endtag(tag)

    def lines(self):
        lines = [" ".join(line.split()) for line in "".join(self.text).splitlines()]
        return list(dict.fromkeys(line for line in lines if line))


def sitemap_pages(site):
    pending = list(site.robots.site_maps() or ())
    checked = set()
    pages = {}
    while pending and len(checked) < 8:
        sitemap = pending.pop(0)
        if sitemap in checked or not is_university_url(sitemap):
            continue
        checked.add(sitemap)
        try:
            root = ElementTree.fromstring(site.fetch(sitemap, HTML_LIMIT))
        except (OSError, ValueError, ElementTree.ParseError) as error:
            print(f"Sitemap unavailable: {sitemap} ({error})")
            continue
        locations = [node.text.strip() for node in root.iter()
                     if node.tag.rsplit("}", 1)[-1] == "loc" and node.text]
        if root.tag.rsplit("}", 1)[-1] == "sitemapindex":
            pending.extend(locations)
        else:
            for location in locations:
                url = public_link(location, sitemap)
                if url:
                    pages[url] = ""
    return list(pages.items())


def document_kind(url, listing_url=""):
    address = (url + " " + listing_url).casefold()
    if "notification" in address or "examination-schedules" in address:
        return "exam-notice"
    if "syllabus" in address:
        return "syllabus"
    if "regulations" in address:
        return "academic-regulation"
    return "university-information"


def metadata(url, title, source_format, listing_url=""):
    result = {
        "title": title,
        "official_url": url,
        "source_format": source_format,
        "document_type": document_kind(url, listing_url),
    }
    if listing_url:
        result["listing_url"] = listing_url
    name_cse_source(result)
    codes = {regulation_key(code).upper() for code in REGULATION_CODE.findall(title)}
    if len(codes) == 1:
        result["regulation"] = codes.pop()
    return result


def name_cse_source(info):
    if info.get("listing_url") == urljoin(BASE_URL, CSE_LISTING):
        title = info["title"]
        if not title.startswith("B.Tech CSE "):
            info["title"] = f"B.Tech CSE — {title}"


def web_page(site, url):
    parser = PublicContent()
    parser.feed(site.fetch(url, HTML_LIMIT).decode("utf-8-sig", errors="replace"))
    links = {}
    for title, href in parser.links:
        target = public_link(href, url)
        if target and not SKIP_PATHS.search(title):
            links[target] = title

    lines = parser.lines()
    title = parser.title.removesuffix(" - Annamacharya University").strip() or (lines[0] if lines else url)
    info = metadata(url, title, "web")
    if parser.published:
        try:
            info["publication_date"] = date.fromisoformat(parser.published[:10]).isoformat()
        except ValueError:
            pass
    text = "\n".join(lines)
    if not text:
        return [], links
    slug = re.sub(r"[^a-z0-9-]", "-", urlsplit(url).path.lower().strip("/")) or "university"
    suffix = hashlib.sha256(url.encode()).hexdigest()[:8]
    return [{"source_filename": f"{slug[:90]}-{suffix}.html", "page_number": 1, "text": text, "metadata": info}], links


def pdf_pages(site, url, title, listing_url):
    path, digest = download_pdf(site, url)
    info = metadata(url, title or path.stem, "pdf", listing_url)
    rows, blank = extract_pages(path, info)
    if "regulation" not in info:
        cover = " ".join(page["text"] for page in rows[:2])
        codes = {regulation_key(code).upper() for code in REGULATION_CODE.findall(cover)}
        if len(codes) == 1:
            info["regulation"] = codes.pop()
    return (rows if len(rows) > len(blank) else []), digest


def crawl(site, max_pages, max_pdfs):
    state = read_json(CRAWL_STATE, {"remaining": [], "visited": []})
    # The curated academic PDFs are also available in the broader site index.
    by_source = {}
    for row in [*read_json(CORPUS, []), *read_json(SITE_CORPUS, [])]:
        info = row.get("metadata", {})
        name_cse_source(info)
        url = info.get("official_url", row["source_filename"])
        by_source.setdefault(url, {})[row["page_number"]] = row
    visited = set(state["visited"]) | set(by_source)
    seen_pdfs = set()
    for url, document in list(by_source.items()):
        first = next(iter(document.values()))
        path = RAW / first["source_filename"]
        if path.suffix.casefold() == ".pdf" and path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in seen_pdfs:
                del by_source[url]
            seen_pdfs.add(digest)
    queue = {urljoin(BASE_URL, part): ("", "") for part in SEEDS}
    queue.update({entry[0]: tuple(entry[1:]) for entry in state["remaining"]})
    if not state["visited"]:
        for url, title in sitemap_pages(site):
            queue.setdefault(url, (title, ""))

    attempted_pages = attempted_pdfs = 0
    remaining = {}
    failed = {}
    while queue:
        url = next(iter(queue))
        title, listing = queue.pop(url)
        if url in visited:
            continue
        is_pdf = urlsplit(url).path.lower().endswith(".pdf")
        if (is_pdf and attempted_pdfs >= max_pdfs) or (not is_pdf and attempted_pages >= max_pages):
            remaining[url] = (title, listing)
            continue
        try:
            if is_pdf:
                attempted_pdfs += 1
                rows, digest = pdf_pages(site, url, title, listing)
                links = {}
                if digest in seen_pdfs:
                    rows = []
                seen_pdfs.add(digest)
            else:
                attempted_pages += 1
                rows, links = web_page(site, url)
            if rows:
                by_source[url] = {row["page_number"]: row for row in rows}
                print(f"Indexed {rows[0]['metadata']['title']} ({len(rows)} records).")
            visited.add(url)
            for link, label in links.items():
                if link not in visited and link not in failed and link not in remaining:
                    # Prioritize PDF evidence linked by the seed listings.
                    if urlsplit(link).path.lower().endswith(".pdf"):
                        queue = {link: (label, url), **queue}
                    else:
                        queue.setdefault(link, (label, url))
        except (OSError, ValueError, PyPdfError) as error:
            print(f"Skipped {url}: {error}")
            failed[url] = (title, listing)

    rows = [record for document in by_source.values() for record in document.values()]
    if not rows:
        raise ValueError("No searchable public content was found.")
    write_json(SITE_CORPUS, rows)
    write_json(CRAWL_STATE, {
        "remaining": [[url, *info] for url, info in {**remaining, **failed}.items()],
        "visited": sorted(visited),
    })
    print(f"Saved {len(rows)} records from {len(by_source)} sources to {SITE_CORPUS.as_posix()}.")
    print(f"Queued for later: {len(remaining)}; fetch failures awaiting retry: {len(failed)}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=20, help="maximum public HTML pages to fetch this run")
    parser.add_argument("--pdfs", type=int, default=6, help="maximum public PDFs to fetch this run")
    args = parser.parse_args()
    if args.pages < 0 or args.pdfs < 0 or not (args.pages or args.pdfs):
        parser.error("Set nonnegative crawl limits and allow at least one fetch.")
    try:
        crawl(UniversitySite(), args.pages, args.pdfs)
    except (OSError, ValueError) as error:
        parser.exit(1, f"University crawl failed: {error}\n")


if __name__ == "__main__":
    main()
