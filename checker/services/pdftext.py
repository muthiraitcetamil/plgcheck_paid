"""Reads text from PDFs.

Tamil text inside PDFs is stored glyph by glyph, so every text-layer reader (pypdf, PyMuPDF, pdftotext) can lose or
reorder letters ("தொன்மையான" becomes "தான் மயான"). So when a PDF contains Tamil, is garbled, or is a scan, the pages
are read as images with OCR (Tesseract + Tamil data) when it is installed. Otherwise the text layer is used, and a
PDF that is clearly garbled is refused with a clear message instead of being scanned as nonsense.
"""
import io
import logging
import re
import unicodedata

logger = logging.getLogger(__name__)

OCR_LANG = "tam+eng"
OCR_DPI = 300
OCR_PAGE_TIMEOUT = 90          # seconds per page

UNREADABLE_MESSAGE = ("The Tamil text in this PDF cannot be read correctly (it uses a font that does not store Tamil "
                      "as normal text). Please upload the Word (.docx) or text (.txt) version, or paste the text.")


class PdfTooLong(Exception):
    def __init__(self, pages):
        self.pages = pages
        super().__init__(f"PDF has {pages} pages")


class UnreadablePdf(ValueError):
    pass


def _mupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        try:
            import fitz as pymupdf
            return pymupdf
        except ImportError:
            return None


_ocr_ok = None


def ocr_available():
    """True when PyMuPDF, pytesseract and the Tesseract Tamil data are all installed."""
    global _ocr_ok
    if _ocr_ok is None:
        try:
            import pytesseract
            _ocr_ok = bool(_mupdf()) and "tam" in pytesseract.get_languages()
        except Exception:  # noqa
            _ocr_ok = False
    return _ocr_ok


def _pages_text(data):
    """([text per page], page_count) from the PDF's own text layer."""
    mu = _mupdf()
    if mu:
        try:
            doc = mu.open(stream=data, filetype="pdf")
            return [p.get_text() for p in doc], doc.page_count
        except Exception:  # noqa
            logger.warning("PyMuPDF could not read the PDF; trying pypdf")
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return [(p.extract_text() or "") for p in reader.pages], len(reader.pages)


def tamil_chars(text):
    return sum(1 for c in text if "\u0b80" <= c <= "\u0bff")


def looks_garbled(text):
    """Detects the typical damage of Tamil text layers: stray Latin-extended / Arabic letters inside the text,
    and words that start with a dependent vowel sign or virama (impossible in correct Tamil)."""
    tokens = text.split()
    if len(tokens) < 5:
        return False
    chars = [c for c in text if not c.isspace()]
    stray = sum(1 for c in chars if 0x0100 <= ord(c) <= 0x02FF or 0x0600 <= ord(c) <= 0x06FF)
    bad_start = sum(1 for t in tokens if 0x0BBE <= ord(t[0]) <= 0x0BCD)
    return stray / max(1, len(chars)) > 0.01 or bad_start / len(tokens) > 0.01


def _join_lines(text):
    """A line wrap inside a paragraph is not a sentence break."""
    return re.sub(r"(?<![.!?\u0964:\n])\n(?!\n)", " ", text)


def _clean_ocr(text):
    text = re.sub("[\u200c\u200d\u200b]", "", text)       # Tesseract adds invisible joiners after Tamil letters
    return unicodedata.normalize("NFC", text)


def _ocr(data, pages):
    """OCR every page. Pages are rendered one by one, then read by several Tesseract processes at the same time."""
    import os
    from concurrent.futures import ThreadPoolExecutor
    import pytesseract
    from PIL import Image
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")        # one thread per Tesseract process; parallelism is ours
    doc = _mupdf().open(stream=data, filetype="pdf")
    images = [Image.open(io.BytesIO(page.get_pixmap(dpi=OCR_DPI).tobytes("png"))) for page in doc]
    workers = max(1, min(8, os.cpu_count() or 1))

    def read(img):
        return pytesseract.image_to_string(img, lang=OCR_LANG, timeout=OCR_PAGE_TIMEOUT)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        out = list(ex.map(read, images))
    return _clean_ocr("\n".join(out))


def extract_pdf(fobj, max_pages=None):
    """Returns (text, page_count, method) where method is "ocr" or "text"."""
    data = fobj.read()
    pages_text, n = _pages_text(data)
    if max_pages and n > max_pages:
        raise PdfTooLong(n)                       # refuse before the slow OCR work
    layer = "\n".join(pages_text)
    scanned = len(layer.split()) < max(5, 5 * n)  # almost no text per page: probably page images
    garbled = looks_garbled(layer)
    if (tamil_chars(layer) or garbled or scanned) and ocr_available():
        try:
            text = _ocr(data, n)
            if len(text.split()) >= 5:
                return _join_lines(text), n, "ocr"
        except Exception:  # noqa
            logger.exception("OCR failed; falling back to the PDF text layer")
    if garbled:
        raise UnreadablePdf(UNREADABLE_MESSAGE)
    return _join_lines(layer), n, "text"
