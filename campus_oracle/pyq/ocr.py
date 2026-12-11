"""Render and recognize textless PDF pages using local tools."""

import os
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from campus_oracle.pyq.uploads import document_worker_environment


def command(arguments):
    result = subprocess.run(
        arguments, capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=25,
        env=document_worker_environment(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise ValueError((result.stderr.strip() or "OCR command failed.")[:400])
    return result.stdout.strip()


def extract_textless(pdf: Path, embedded: list[str], selected: list[int] | None = None):
    """Keep original PDF page positions and report failures independently."""
    missing = [n for n, text in enumerate(embedded, 1) if not text.strip()]
    if selected is not None:
        missing = [n for n in missing if n in selected]
    if not missing:
        return embedded[:], [], []
    render = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    binding = importlib.util.find_spec("tesserocr")
    if not render or not (tesseract or binding):
        return embedded[:], [], [{"page": n, "error": "OCR needs Poppler and Tesseract (CLI or Python extra)."} for n in missing]
    pages = embedded[:]
    success = []
    errors = []
    with tempfile.TemporaryDirectory(dir=pdf.parent) as folder:
        prefix = Path(folder) / "scan"
        image = prefix.with_suffix(".png")
        for page in missing:
            try:
                command([render, "-f", str(page), "-l", str(page), "-r", "200", "-scale-to", "2400",
                         "-gray", "-png", "-singlefile", str(pdf), str(prefix)])
                if tesseract:
                    text = command([tesseract, str(image), "stdout", "-l",
                                    os.getenv("CAMPUS_ORACLE_OCR_LANGUAGE", "eng")])
                else:
                    script = Path(__file__).with_name("ocr_image.py")
                    text = command([sys.executable, "-I", str(script), str(image)])
                if not text:
                    raise ValueError("OCR found no text.")
                if len(text) > 50_000:
                    raise ValueError("OCR output exceeded the page limit.")
                pages[page - 1] = text
                success.append(page)
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                errors.append({"page": page, "error": str(error)[:450]})
            finally:
                image.unlink(missing_ok=True)
    return pages, success, errors
