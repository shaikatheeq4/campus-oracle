# Campus Oracle

Campus Oracle is a web app for looking up university regulations and syllabi, asking questions with source citations, and browsing a catalog of previous exam papers. This demo includes academic reference text from Annamacharya University and a SQLite catalog with exam paper links.

## Run the demo

With Docker installed, run these commands from the repository root.

```sh
docker build -t campus-oracle .
docker run --rm -p 127.0.0.1:8000:8000 campus-oracle
```

Open [Campus Oracle](http://localhost:8000/) for the academic assistant or the [exam paper catalog](http://localhost:8000/papers). The [readiness endpoint](http://localhost:8000/ready) reports whether the service is ready.

For AI-generated answers, start the container with `-e OPENAI_API_KEY` after exporting that variable in your shell. To use Gemini, pass `-e CAMPUS_ORACLE_PROVIDER=gemini -e GEMINI_API_KEY` and export `GEMINI_API_KEY` first. Keep provider keys out of source control. The image enables demo mode, which disables student write endpoints.

## Repository layout

| Path | Contents |
| --- | --- |
| [`campus_oracle/web.py`](campus_oracle/web.py) | FastAPI entry point, academic assistant routes, and health checks |
| [`campus_oracle/`](campus_oracle/) | Academic document ingestion, search, citation, and answer generation |
| [`campus_oracle/pyq/`](campus_oracle/pyq/) | Exam paper catalog, curriculum, moderation, and SQLite migrations |
| [`campus_oracle/static/`](campus_oracle/static/) | Browser UI for the assistant, paper catalog, and moderation |
| [`seed-data/`](seed-data/) | Demo academic corpus and exam paper catalog |
| [`Dockerfile`](Dockerfile), [`pyproject.toml`](pyproject.toml), [`uv.lock`](uv.lock) | Container build and Python dependency definitions |

## Data and sources

The demo bundles extracted academic reference text and catalog metadata. The catalog links to source pages and ships with zero exam paper PDF files. Use the university's original sources for official requirements.
