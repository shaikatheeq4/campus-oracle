# Campus Oracle

Campus Oracle helps students find university regulations, syllabi, and previous exam papers. The academic assistant returns page-level citations and source excerpts so students can verify an answer against the original document. The demo uses academic references from Annamacharya University and a searchable SQLite catalog of previous exam papers.

## Run locally

Install Docker, then run:

```sh
git clone https://github.com/shaikatheeq4/campus-oracle.git
cd campus-oracle
docker build -t campus-oracle .
docker run --rm -p 127.0.0.1:8000:8000 campus-oracle
```

Open the [academic assistant](http://localhost:8000/), the [exam paper catalog](http://localhost:8000/papers), or the [interactive API docs](http://localhost:8000/docs). The [readiness endpoint](http://localhost:8000/ready) checks that the document index and paper catalog are available.

### Two-minute walkthrough

1. Ask **What are the promotion requirements from second year to third year under AU24?** The assistant has a direct answer path for this rule, so you can inspect the cited excerpt without an API key.
2. Open **Exam Papers**, choose a branch and semester, and open a result to inspect its source link. The demo bundles catalog metadata and links. Exam paper PDFs are hosted by their sources.
3. To try model-generated answers, export an API key in your shell and add the appropriate flags before the image name in the `docker run` command.

| Provider | Docker flags |
| --- | --- |
| OpenAI (default) | `-e OPENAI_API_KEY` |
| Gemini | `-e CAMPUS_ORACLE_PROVIDER=gemini -e GEMINI_API_KEY` |

The container runs in demo mode, which disables student write endpoints.

## How it works

| Component | Implementation |
| --- | --- |
| Web app | FastAPI serves a vanilla JavaScript interface and loads the document index and paper catalog at startup. |
| Academic search | Page-level text keeps the source filename and page number. An in-memory TF-IDF index ranks passages by cosine similarity. A requested regulation narrows the corpus before retrieval. |
| Answer generation | Dedicated parsers handle supported rules and syllabus lookups directly. For other questions, OpenAI or Gemini drafts claims from retrieved passages. The app checks that every quoted citation appears on its cited page, then asks the provider to review whether the evidence supports the claims. |
| Exam paper catalog | A versioned SQLite schema stores papers, course offerings, and sources. The API returns verified records with provenance and supports paginated filtering by subject, branch, regulation, and semester. |

## Engineering decisions

- **Evidence and abstention.** The API has an explicit `insufficient_evidence` result. It can return matching passages when it has evidence to show but cannot produce a supported answer. This gives students something to inspect and makes the failure case visible in the UI.
- **Retrieval and latency.** In-memory lexical search keeps the demo self-contained. Vocabulary differences can hurt recall, and the model path makes a second provider call for evidence review. Direct answers for known academic rules avoid those calls.
- **Data consistency.** The catalog reads result counts, page rows, and provenance in one SQLite transaction so a response reflects a single snapshot. The migration scripts version the schema as the catalog grows.
- **Evaluation.** The evaluation CLI accepts questions with expected source pages and reports retrieval hit rate at three. Its academic checks also support direct answers, citations, and an optional live-provider abstention check.

## Start reading the code

| Path | What to look for |
| --- | --- |
| [`web.py`](campus_oracle/web.py) | Startup, `POST /ask`, and readiness |
| [`search.py`](campus_oracle/search.py) and [`answer.py`](campus_oracle/answer.py) | Regulation scoping, passage ranking, citation validation, and answer review |
| [`pyq/routes.py`](campus_oracle/pyq/routes.py), [`pyq/db.py`](campus_oracle/pyq/db.py), and [migrations](campus_oracle/pyq/migrations/) | Catalog endpoints, filtering, and schema |
| [`evaluate.py`](campus_oracle/evaluate.py) | Retrieval and answer evaluation |
| [`Dockerfile`](Dockerfile) and [`seed-data/`](seed-data/) | Reproducible demo setup, document extracts, and paper catalog |

Use the university’s original sources for official academic requirements.
