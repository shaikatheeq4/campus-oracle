"""Read-only public endpoints for verified question papers."""

import logging
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse

from campus_oracle.pyq import db, uploads
from campus_oracle.pyq.models import Paper, PaperFilters, PaperPage

router = APIRouter(prefix="/api/pyq", tags=["Previous Year Papers"])
logger = logging.getLogger(__name__)


def read_catalog(request: Request):
    path = getattr(request.app.state, "pyq_db", None)
    if path is None:
        raise HTTPException(503, "The question paper catalog is unavailable.")
    try:
        with db.connect(path, read_only=True) as connection:
            # Totals, page rows, and provenance must reflect the same database snapshot.
            connection.execute("BEGIN")
            yield connection
    except sqlite3.Error:
        logger.exception("Could not read the question paper catalog")
        raise HTTPException(503, "The question paper catalog is unavailable.") from None


Catalog = Annotated[sqlite3.Connection, Depends(read_catalog)]
PaperId = Annotated[int, Path(ge=1, le=2**63 - 1)]


@router.get("/papers/filters")
def filter_options(connection: Catalog):
    return db.catalog_filters(connection)


@router.get("/papers")
def papers(filters: Annotated[PaperFilters, Query()], connection: Catalog) -> PaperPage:
    items, total = db.list_papers(connection, filters)
    return PaperPage(items=items, total=total, page=filters.page, page_size=filters.page_size)


@router.get("/papers/{paper_id}")
def paper(paper_id: PaperId, connection: Catalog) -> Paper:
    item = db.get_paper(connection, paper_id)
    if item is None:
        raise HTTPException(404, "Question paper not found.")
    return Paper.model_validate(item)


def serve_pdf(paper_id, connection, request, *, download):
    record = db.approved_file(connection, paper_id, download=download)
    if record:
        root = uploads.storage_root(request.app.state.pyq_db).resolve()
        file = (root / (record["sha256"] + ".pdf")).resolve()
        if file.is_relative_to(root) and file.is_file():
            return FileResponse(
                file, filename=f"question-paper-{paper_id}.pdf", media_type="application/pdf",
                content_disposition_type="attachment" if download else "inline",
                headers={"X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN",
                         "Cache-Control": "private, no-store"},
            )
    raise HTTPException(404, "This PDF is unavailable for this action.")


@router.get("/papers/{paper_id}/pdf", response_class=FileResponse)
def view_pdf(paper_id: PaperId, connection: Catalog, request: Request):
    return serve_pdf(paper_id, connection, request, download=False)


@router.get("/papers/{paper_id}/download", response_class=FileResponse)
def download_pdf(paper_id: PaperId, connection: Catalog, request: Request):
    return serve_pdf(paper_id, connection, request, download=True)
