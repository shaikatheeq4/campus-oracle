"""Publish links to reviewed official archive papers without copying their PDFs."""

import json

from campus_oracle.pyq import db, uploads
from campus_oracle.pyq.models import PaperReview


def candidate_details(connection, candidate_id):
    row = connection.execute("""
        SELECT c.id, c.source_id, c.original_url, c.metadata_json, u.name AS university, u.code AS university_code
        FROM source_candidates c JOIN sources s ON s.id = c.source_id JOIN universities u ON u.id = s.university_id
        WHERE c.id = ? AND s.source_kind = 'official'
    """, (candidate_id,)).fetchone()
    return dict(row) if row else None


def publish_candidate(catalog, candidate_id, review: PaperReview):
    with db.connect(catalog) as connection:
        connection.execute("BEGIN IMMEDIATE")
        candidate = candidate_details(connection, candidate_id)
        if candidate is None:
            raise LookupError("Official paper candidate not found.")
        url = candidate["original_url"]
        if not db.public_url(url):
            raise ValueError("The candidate has no valid original HTTPS link.")
        metadata = json.loads(candidate["metadata_json"])
        if review.university_code != candidate["university_code"]:
            raise ValueError("The paper university must match the official archive.")
        if review.exam_year != metadata.get("exam_year") or review.regulation != metadata.get("regulation"):
            raise ValueError("The exam year and regulation must match the official archive.")
        if review.subject.casefold() != metadata.get("subject", "").casefold():
            raise ValueError("The paper subject must match the official archive.")
        existing = connection.execute("""
            SELECT paper_id FROM paper_sources
            WHERE source_id = ? AND original_url = ? AND verification_status = 'verified'
        """, (candidate["source_id"], url)).fetchone()
        if existing:
            return existing[0], False
        link_review = review.model_copy(update={
            "university": candidate["university"], "original_url": url, "link_allowed": True,
            "view_allowed": False, "download_allowed": False, "analysis_allowed": False,
        })
        paper_id, _ = uploads.save_review(connection, None, link_review, None, candidate["source_id"])
        return paper_id, True
