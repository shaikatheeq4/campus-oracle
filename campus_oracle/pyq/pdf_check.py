"""Validate PDF structure in a separate, time-limited process."""

import json
import re
import sys

from pypdf import PdfReader
from pypdf.generic import DictionaryObject


def active_content(reader):
    root = reader.root_object
    names = root.get("/Names")
    names = names.get_object() if names else {}
    action = root.get("/OpenAction")
    if ("/AcroForm" in root or "/AA" in root or "/AF" in root
            or (action and isinstance(action.get_object(), DictionaryObject))
            or "/JavaScript" in names or "/EmbeddedFiles" in names):
        return True
    for page in reader.pages:
        if "/AA" in page or "/AF" in page:
            return True
        annotations = page.get("/Annots")
        for entry in annotations.get_object() if annotations else ():
            note = entry.get_object()
            if (note.get("/Subtype") in {"/FileAttachment", "/RichMedia", "/Screen", "/Sound", "/Movie", "/Widget", "/3D"}
                    or "/AA" in note or "/A" in note):
                return True
    return False


def syllabus_text(text):
    markers = (
        r"\bcourse (?:objectives|outcomes)\b",
        r"\b(?:course structure|syllab(?:us|i)|academic regulations)\b",
        r"\bunit\s*[-–:]?\s*(?:i{1,3}|iv|v|[1-5])\b",
        r"\b(?:textbooks|text books|reference books)\b",
    )
    normalized = " ".join(text.casefold().split())
    return sum(bool(re.search(marker, normalized)) for marker in markers) >= 3


def main():
    try:
        with open(sys.argv[1], "rb") as stream:
            if not stream.read(8).startswith(b"%PDF-"):
                return 1
            stream.seek(0)
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted:
                return 1
            pages = len(reader.pages)
            if not 1 <= pages <= 100:
                return 1
            public = "--public" in sys.argv
            if public and active_content(reader):
                return 2
            output_paths = [argument for argument in sys.argv[2:] if argument != "--public"]
            if output_paths or public:
                remaining = 2_000_000
                text = []
                for index, page in enumerate(reader.pages):
                    if not output_paths and index == 5:
                        break
                    value = page.extract_text() or ""
                    remaining -= len(value)
                    if remaining < 0:
                        return 1
                    text.append(value)
                if public and syllabus_text("\n".join(text[:5])):
                    return 3
            if output_paths:
                with open(output_paths[0], "w", encoding="utf-8") as output:
                    json.dump(text, output, ensure_ascii=False)
    except Exception:
        # The caller returns a fixed error and never exposes untrusted parser diagnostics.
        return 1
    print(pages)
    return 0


if __name__ == "__main__":
    sys.exit(main())
