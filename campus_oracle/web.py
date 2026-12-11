"""Serve the Campus Oracle question page and answer API."""

import argparse
import getpass
import logging
import os
import re
import sqlite3
import warnings
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from campus_oracle.answer import (
    INSUFFICIENT_EVIDENCE,
    REGULATION_MISMATCH,
    Claim,
    ProviderError,
    ProviderTimeout,
    answer_question,
)
from campus_oracle.pyq import db as pyq_db
from campus_oracle.pyq.admin import router as pyq_admin_router
from campus_oracle.pyq.routes import router as pyq_router
from campus_oracle.pyq.student import router as pyq_student_router
from campus_oracle.search import Passage, SearchIndex, evidence_passages, load_index, select_regulation
from campus_oracle.security import RequestLimits, WebSecurity
from campus_oracle.syllabus import find_full_syllabus

PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
DATA_DIR = PACKAGE_DIR.parent / "data"
LOCAL_SYLLABUS = DATA_DIR / "processed" / "syllabus pdf.json"
UNIVERSITY_CORPUS = DATA_DIR / "processed" / "annamacharya.json"
WEBSITE_CORPUS = DATA_DIR / "processed" / "annamacharya-website.json"
ACADEMIC_SUPPLEMENT = DATA_DIR / "processed" / "annamacharya-academic-supplement.json"
RAW_DIR = DATA_DIR / "raw"
SAMPLE_QUOTE = re.compile(r"Execute\s+any\s+10\s+experiments", re.IGNORECASE)
logger = logging.getLogger(__name__)


class AskRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    regulation: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    source_filename: Annotated[str, StringConstraints(min_length=1, max_length=255)] | None = None


class AskResponse(BaseModel):
    status: Literal["answered", "insufficient_evidence", "provider_timeout"]
    claims: list[Claim]
    message: str | None = None
    passages: list[Passage] | None = None
    full_syllabus: bool = False


def display_title(filename, metadata):
    title = metadata.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    title = re.sub(r"^[a-f0-9]{10}-", "", Path(filename).stem)
    title = re.sub(r"(?:[\s_.-]+pdf)+$", "", title, flags=re.IGNORECASE)
    return " ".join(re.split(r"[_\s]+", title)).strip().capitalize() or "Syllabus"


def local_pdf(filename):
    if Path(filename).name != filename or Path(filename).suffix.casefold() != ".pdf":
        return None
    root = RAW_DIR.resolve()
    for folder in (root, root / "annamacharya"):
        path = (folder / filename).resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    return None


def official_pdf_url(metadata):
    candidate = metadata.get("official_url")
    if isinstance(candidate, str):
        try:
            url = urlsplit(candidate)
            if url.scheme in {"http", "https"} and url.hostname and url.username is None:
                return candidate
        except ValueError:
            pass
    return None


def document_details(pages):
    first = pages[0]
    filename = first["source_filename"]
    metadata = first.get("metadata", {})
    pdf_url = official_pdf_url(metadata)
    if local_pdf(filename):
        pdf_url = "/source-pdf?" + urlencode({"filename": filename})

    sample = None
    for page in pages:
        text = page["text"]
        match = SAMPLE_QUOTE.search(text)
        if match:
            sample = {"page_number": page["page_number"], "quote": match[0]}
            break
        if sample is None:
            line = next((line.strip() for line in text.splitlines() if 45 <= len(line.strip()) <= 150), None)
            if line:
                sample = {"page_number": page["page_number"], "quote": line}

    return {
        "source_filename": filename,
        "title": display_title(filename, metadata),
        "regulation": metadata.get("regulation"),
        "source_format": metadata.get("source_format", "pdf"),
        "page_count": metadata.get("source_page_count", len(pages)),
        "pdf_url": pdf_url,
        "example": sample,
    }


def corpus_files():
    default = next((path for path in (WEBSITE_CORPUS, UNIVERSITY_CORPUS) if path.is_file()), LOCAL_SYLLABUS)
    configured = os.environ.get("CAMPUS_ORACLE_EXTRACTED_JSON")
    syllabus = Path(configured) if configured else default
    supplement = ACADEMIC_SUPPLEMENT if not configured and ACADEMIC_SUPPLEMENT.is_file() else None
    return syllabus, supplement


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.request_limits = RequestLimits()
    syllabus, supplement = corpus_files()
    try:
        app.state.index = load_index(syllabus, supplement)
        if not app.state.index.passages:
            raise ValueError("The document has no searchable text.")
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Could not load extracted syllabus {syllabus}: {error}") from None
    app.state.source_pages = {}
    for page in app.state.index.pages:
        app.state.source_pages.setdefault(page["source_filename"], []).append(page)
    app.state.documents = [document_details(pages) for pages in app.state.source_pages.values()]
    catalog = Path(os.environ.get("CAMPUS_ORACLE_PYQ_DB") or DATA_DIR / "pyq" / "catalog.sqlite3")
    app.state.pyq_db = None
    try:
        pyq_db.migrate(catalog)
    except (OSError, ValueError, sqlite3.Error):
        logger.exception("Could not initialize the question paper catalog")
    else:
        app.state.pyq_db = catalog
    yield


app = FastAPI(title="Campus Oracle", lifespan=lifespan)
app.add_middleware(WebSecurity)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(pyq_router)
app.include_router(pyq_admin_router)
app.include_router(pyq_student_router)


@app.get("/", include_in_schema=False)
@app.get("/papers", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/papers/admin", include_in_schema=False)
def paper_administration():
    return FileResponse(STATIC_DIR / "paper-admin.html", headers={"Cache-Control": "no-store"})

@app.get("/documents")
def documents(request: Request):
    return request.app.state.documents


@app.get("/source-pdf", include_in_schema=False)
def source_pdf(filename: str, request: Request):
    if filename in request.app.state.source_pages:
        path = local_pdf(filename)
        if path:
            return FileResponse(
                path, media_type="application/pdf", filename=path.name, content_disposition_type="inline"
            )
    raise HTTPException(status_code=404, detail="This PDF is not available in the active index.")



@app.get("/health")
def health(request: Request):
    index = request.app.state.index
    documents = {}
    for page in index.pages:
        documents[page["source_filename"]] = page.get("metadata", {})
    provider = os.environ.get("CAMPUS_ORACLE_PROVIDER", "openai").strip().casefold()
    key_name = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}.get(provider)
    return {
        "status": "ok",
        "pages": len(index.pages),
        "documents": documents,
        "provider": provider,
        "provider_key_configured": bool(key_name and os.environ.get(key_name, "").strip()),
    }


@app.get("/ready")
def readiness(request: Request):
    catalog = request.app.state.pyq_db
    if catalog is None or not request.app.state.index.passages:
        raise HTTPException(503, "The syllabus index or paper catalog is unavailable.")
    try:
        with pyq_db.connect(catalog, read_only=True) as connection:
            connection.execute("SELECT id FROM papers LIMIT 1").fetchone()
    except (OSError, sqlite3.Error):
        raise HTTPException(503, "The question paper catalog is unavailable.") from None
    return {"status": "ready"}


@app.post("/ask", responses={503: {"description": "Answer provider unavailable"}})
def ask(body: AskRequest, request: Request) -> AskResponse:
    index = request.app.state.index
    if body.source_filename is not None:
        pages = request.app.state.source_pages.get(body.source_filename)
        if not pages:
            raise HTTPException(status_code=404, detail="This source is not loaded.")
        if len(pages) != len(index.pages):
            index = SearchIndex(pages)
    index = select_regulation(index, body.question, body.regulation)
    if index is None:
        return AskResponse(status="insufficient_evidence", claims=[], message=REGULATION_MISMATCH)
    try:
        claims = answer_question(index, body.question)
    except ProviderTimeout as error:
        return AskResponse(
            status="provider_timeout",
            claims=[],
            message=str(error),
            passages=evidence_passages(index, body.question),
        )
    except ProviderError as error:
        return JSONResponse(
            status_code=503,
            content={"detail": str(error), "passages": [asdict(p) for p in evidence_passages(index, body.question)]},
        )

    if not claims:
        return AskResponse(
            status="insufficient_evidence", claims=[], message=INSUFFICIENT_EVIDENCE,
            passages=evidence_passages(index, body.question),
        )
    return AskResponse(
        status="answered",
        claims=claims,
        full_syllabus=find_full_syllabus(index.pages, body.question) is not None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("gemini", "openai"), required=True)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    key_name = f"{args.provider.upper()}_API_KEY"
    api_key = os.environ.get(key_name, "").strip()
    if not api_key:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                api_key = getpass.getpass(f"{key_name} (input hidden): ").strip()
        except (EOFError, getpass.GetPassWarning):
            parser.exit(1, f"Open an interactive terminal to enter {key_name} securely.\n")
        except KeyboardInterrupt:
            parser.exit(130, "\nServer startup cancelled.\n")
    if not api_key:
        parser.exit(1, f"{key_name} is empty. Server was not started.\n")

    # Start the app in this process so it uses the key entered above.
    os.environ[key_name] = api_key
    os.environ["CAMPUS_ORACLE_PROVIDER"] = args.provider
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
