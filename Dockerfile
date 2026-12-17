FROM ghcr.io/astral-sh/uv:0.12.16 AS uv
FROM python:3.12-slim

COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-eng util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --user-group --uid 10001 oracle

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY campus_oracle ./campus_oracle
RUN install -d -o oracle -g oracle /app/data

ENV CAMPUS_ORACLE_DEMO_MODE=1
COPY --chown=oracle:oracle seed-data/ /app/data/
USER oracle
RUN /app/.venv/bin/python -m campus_oracle.pyq.import_links /app/data/pyq/practice-paper-links.json
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=3).close()"]
ENTRYPOINT ["/bin/sh", "/app/campus_oracle/container-start.sh"]
CMD ["/app/.venv/bin/python", "-m", "uvicorn", "campus_oracle.web:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
