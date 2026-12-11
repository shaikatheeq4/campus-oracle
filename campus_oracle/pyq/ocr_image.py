"""Run the optional Tesseract Python binding in an isolated worker."""

import os
import sys
from pathlib import Path

from tesserocr import PyTessBaseAPI


def main():
    options = {"lang": os.getenv("CAMPUS_ORACLE_OCR_LANGUAGE", "eng")}
    local_data = Path(__file__).resolve().parents[2] / "data" / "pyq" / "tessdata"
    model_path = os.getenv("TESSDATA_PREFIX") or (str(local_data) if local_data.is_dir() else None)
    if model_path:
        options["path"] = model_path
    with PyTessBaseAPI(**options) as engine:
        engine.SetImageFile(sys.argv[1])
        sys.stdout.reconfigure(encoding="utf-8")
        print(engine.GetUTF8Text())


if __name__ == "__main__":
    main()
