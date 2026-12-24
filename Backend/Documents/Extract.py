"""Extracts text and locations from documents. Files are only read, never executed."""
import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from Backend import Ocr
from Backend.Logger import get_logger

log = get_logger("extract")

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_UNPACKED_BYTES = 300 * 1024 * 1024  # guards against zip bombs in DOCX and PPTX
MAX_CHARS = 3_000_000
MAX_OCR_PAGES = 50
CSV_ROWS_PER_SEGMENT = 10

IMAGE_TYPES = {".png", ".jpg", ".jpeg"}


class DocumentError(RuntimeError):
    """The file cannot be used. The message is safe to show to the user."""


@dataclass(frozen=True)
class Segment:
    text: str
    location: str = ""  # "page 3", "slide 2", "rows 1-10" or a section name


@dataclass
class Extracted:
    segments: List[Segment]
    metadata: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


Progress = Callable[[str], None]  # may raise to cancel


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if b"\0" in data[:4096]:
        raise DocumentError("this is not a text file")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _check_archive(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise DocumentError("the file is too large once unpacked")


def _office_metadata(properties) -> Dict[str, str]:
    return {k: str(v) for k, v in (("title", properties.title), ("author", properties.author)) if v}


def _pdf(data: bytes, progress: Progress) -> Extracted:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentError("the PDF is password-protected")
    result, scanned, count = Extracted([]), [], len(reader.pages)
    for number, page in enumerate(reader.pages, 1):
        progress(f"page {number}/{count}")
        try:
            text = page.extract_text() or ""
        except Exception as e:  # one damaged page should not lose the others
            log.warning("Page %d could not be read: %s", number, type(e).__name__)
            result.warnings.append(f"page {number} could not be read")
            continue
        if text.strip():
            result.segments.append(Segment(text, f"page {number}"))
        else:
            scanned.append((number, page))

    unread, reason = [], ""
    for index, (number, page) in enumerate(scanned):
        progress(f"reading scanned page {number}")
        text = ""
        if not reason and index < MAX_OCR_PAGES:
            try:
                text = "\n".join(filter(None, (Ocr.read_text(i.data) for i in page.images)))
            except Ocr.OcrUnavailable as e:
                reason = str(e)
            except Exception as e:
                log.warning("OCR failed on page %d: %s", number, type(e).__name__)
        if text.strip():
            result.segments.append(Segment(text, f"page {number}"))
        else:
            unread.append(str(number))
    if unread:
        if not result.segments and reason:
            raise DocumentError(f"it looks like a scanned PDF. {reason}")
        shown = ", ".join(unread[:10]) + (", ..." if len(unread) > 10 else "")
        result.warnings.append(f"no text on page(s) {shown}")
    result.segments.sort(key=lambda s: int(s.location.split()[1]))
    info = reader.metadata or {}
    result.metadata = {k: str(info[f"/{k.title()}"]) for k in ("title", "author")
                       if info.get(f"/{k.title()}")}
    result.metadata["pages"] = str(count)
    return result


def _table_text(table) -> str:
    return "\n".join(" | ".join(c.text.strip() for c in row.cells) for row in table.rows)


def _docx(data: bytes, progress: Progress) -> Extracted:
    from docx import Document
    from docx.table import Table
    _check_archive(data)
    document = Document(io.BytesIO(data))
    # Word files store no page numbers, so sections are identified by heading.
    segments, heading, lines = [], "", []

    def flush():
        if any(line.strip() for line in lines):
            segments.append(Segment("\n".join(lines), f'section "{heading[:80]}"' if heading else ""))
        lines.clear()

    for block in document.iter_inner_content():
        progress("reading text")
        if isinstance(block, Table):
            lines.append(_table_text(block))
        elif block.text.strip():
            if (block.style.name if block.style else "").startswith(("Heading", "Title")):
                flush()
                heading = block.text.strip()
            lines.append(block.text)
    flush()
    return Extracted(segments, _office_metadata(document.core_properties))


def _shape_text(shapes) -> List[str]:
    lines = []
    for shape in shapes:
        if hasattr(shape, "shapes"):  # group
            lines += _shape_text(shape.shapes)
        elif shape.has_text_frame:
            lines.append(shape.text_frame.text)
        elif getattr(shape, "has_table", False):
            lines.append(_table_text(shape.table))
    return [line for line in lines if line.strip()]


def _pptx(data: bytes, progress: Progress) -> Extracted:
    from pptx import Presentation
    _check_archive(data)
    presentation, segments = Presentation(io.BytesIO(data)), []
    count = len(presentation.slides)
    for number, slide in enumerate(presentation.slides, 1):
        progress(f"slide {number}/{count}")
        lines = _shape_text(slide.shapes)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"Speaker notes: {notes}")
        if lines:
            segments.append(Segment("\n".join(lines), f"slide {number}"))
    return Extracted(segments, {**_office_metadata(presentation.core_properties),
                                "slides": str(count)})


def _txt(data: bytes, progress: Progress) -> Extracted:
    return Extracted([Segment(_decode(data))])


def _csv(data: bytes, progress: Progress) -> Extracted:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text, newline=""), dialect)
            if any(c.strip() for c in r)]
    if not rows:
        return Extracted([])
    header, body, segments = rows[0], rows[1:], []
    if not body:
        return Extracted([Segment(", ".join(header), "header")])
    for start in range(0, len(body), CSV_ROWS_PER_SEGMENT):
        progress(f"row {start + 1}/{len(body)}")
        group = body[start:start + CSV_ROWS_PER_SEGMENT]
        # Repeating the column names keeps every row meaningful on its own.
        lines = ["; ".join(f"{header[i] if i < len(header) else f'column {i + 1}'}: {value}"
                           for i, value in enumerate(row)) for row in group]
        segments.append(Segment("\n".join(lines), f"rows {start + 1}-{start + len(group)}"))
    return Extracted(segments, {"rows": str(len(body)), "columns": ", ".join(header)[:500]})


def _image(data: bytes, progress: Progress) -> Extracted:
    progress("reading the image")
    try:
        return Extracted([Segment(Ocr.read_text(data), "image")])
    except Ocr.OcrUnavailable as e:
        raise DocumentError(str(e)) from e


_READERS = {".pdf": _pdf, ".docx": _docx, ".pptx": _pptx, ".txt": _txt, ".csv": _csv,
            **{t: _image for t in IMAGE_TYPES}}
SUPPORTED_TYPES = tuple(_READERS)


def read_file(path: Path) -> bytes:
    """Validate a file and return its content."""
    if path.suffix.lower() not in _READERS:
        raise DocumentError("this file type is not supported. Use PDF, DOCX, PPTX, TXT, CSV, PNG or JPG")
    try:
        if not path.is_file():
            raise DocumentError("the file was not found")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise DocumentError(f"the file is larger than {MAX_FILE_BYTES // 1024 // 1024} MB")
        data = path.read_bytes()
    except OSError as e:
        raise DocumentError("the file could not be opened") from e
    if not data.strip():
        raise DocumentError("the file is empty")
    return data


def extract(name: str, data: bytes, progress: Optional[Progress] = None) -> Extracted:
    reader = _READERS[Path(name).suffix.lower()]
    cancelled = []

    def report(message: str) -> None:
        try:
            (progress or (lambda _: None))(message)
        except Exception as e:
            cancelled.append(e)
            raise

    try:
        result = reader(data, report)
    except DocumentError:
        raise
    except Exception as e:
        if cancelled:
            raise cancelled[0]
        # Parser messages can quote file content, so only the type is logged.
        log.warning("Could not read a %s file: %s", Path(name).suffix, type(e).__name__)
        raise DocumentError("the file is damaged or is not really this type") from e

    segments, total = [], 0
    for segment in result.segments:
        text = re.sub(r"[ \t\u00a0]+", " ", segment.text.replace("\r", "").replace("\0", ""))
        text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
        if not text:
            continue
        if total + len(text) > MAX_CHARS:
            result.warnings.append("the document is very long, so the end was not indexed")
            break
        segments.append(Segment(text, segment.location))
        total += len(text)
    if not segments:
        raise DocumentError("no readable text was found")
    result.segments = segments
    return result
