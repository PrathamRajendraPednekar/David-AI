"""Local text recognition with EasyOCR, shared by chat images and documents."""
import threading

from Backend.Logger import get_logger

log = get_logger("ocr")
_reader = None
_lock = threading.Lock()


class OcrUnavailable(RuntimeError):
    """Safe to show to the user."""


def read_text(image) -> str:
    """Recognise text in an image given as a path or as encoded bytes."""
    global _reader
    try:
        import easyocr
    except ImportError as e:
        raise OcrUnavailable("Reading text from images needs EasyOCR. Install it with: "
                             "pip install -r requirements-optional.txt") from e
    with _lock:
        if _reader is None:
            _reader = easyocr.Reader(["en"], gpu=False, verbose=False)
        return "\n".join(_reader.readtext(image, detail=0)).strip()
