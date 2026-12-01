"""Upload -> local parsing -> quota/size/toggle checks -> immediate Celery dispatch. No payment step exists."""
import hashlib
import math

from django.db import transaction

from checker.models import Submission, SystemSettings
from . import gate, pdftext, pricing, text as T
from .quota import QuotaExceeded, check as check_quota, free_today_count

ALLOWED = {"pdf", "docx", "txt"}
MAX_BYTES = 10 * 1024 * 1024


class IntakeError(Exception):
    pass


def create_submission(user, title, upload, pasted, include_bibliography, include_quotes,
                      exclude_short_matches, min_match_words, parent=None):
    cfg = SystemSettings.load()
    if not cfg.system_enabled:
        raise IntakeError(cfg.maintenance_message or "Scanning is temporarily paused. Please try again later.")

    pages, extra = None, {}
    if upload:
        ext = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
        if ext not in ALLOWED:
            raise IntakeError("Only .pdf, .docx and .txt files are supported.")
        if upload.size > MAX_BYTES:
            raise IntakeError("File is larger than 10 MB.")
        try:
            raw, pages, extra = T.extract_text(upload, ext, max_pages=cfg.max_pages_per_scan)
        except pdftext.PdfTooLong as exc:
            raise IntakeError(f"This document is too large ({exc.pages} pages). The limit is "
                              f"{cfg.max_pages_per_scan} pages / {cfg.max_words_per_scan:,} words per scan.")
        except pdftext.UnreadablePdf as exc:
            raise IntakeError(str(exc))
        except Exception as exc:  # noqa
            raise IntakeError(f"Could not read this file: {exc}")
        upload.seek(0)
        fname, ftype, fsize = upload.name, ext, upload.size
    else:
        raw, fname, ftype, fsize = pasted or "", "", "text", len((pasted or "").encode())

    text, flags = T.clean_and_flag(raw)
    flags.update(extra)
    words = len(text.split())
    if words < 3:
        raise IntakeError("No readable text found. Scanned/image PDFs need OCR before upload." if upload
                          else "Please enter at least 3 words.")
    pages = pages or max(1, math.ceil(words / 300))

    if words > cfg.max_words_per_scan or pages > cfg.max_pages_per_scan:
        raise IntakeError(f"This document is too large ({pages} pages / {words:,} words). "
                          f"The limit is {cfg.max_pages_per_scan} pages / {cfg.max_words_per_scan:,} words per scan.")

    if not cfg.payments_enabled:
        check_quota(user, cfg)   # raises QuotaExceeded - the view shows the friendly "quota exceeded" page

    sub = Submission(
        user=user, title=(title or fname or "Pasted text")[:200], original_filename=fname, file_type=ftype,
        file_size=fsize, raw_text=raw, text=text, text_hash=hashlib.sha256(text.encode()).hexdigest(),
        language=T.detect_language(text), word_count=words, page_count=pages, integrity_flags=flags, parent=parent,
        exclude_bibliography=not include_bibliography, exclude_quotes=not include_quotes,
        exclude_short_matches=exclude_short_matches,
        min_match_words=min_match_words or cfg.default_min_match_words,
        status=Submission.Status.QUEUED)
    if upload:
        sub.file.save(upload.name, upload, save=False)

    p = T.plan(text, sub, parent)   # local planning only, uses this submission's own exclusion settings
    sub.sentence_count = len(p["sents"])
    sub.new_sentence_count = sub.est_queries = len(p["to_scan"])
    if parent:
        sub.overlap_percent, _ = T.sentence_overlap(text, parent.text)
    # Free or paid? Decided from LOCAL numbers only (pages, words, free scans used today): no search happens here.
    if cfg.payments_enabled:
        fee, breakdown = pricing.calculate_fee(pages, bool(parent), sub.overlap_percent, cfg)
        free = (pages <= cfg.free_max_pages and words <= cfg.free_max_words
                and free_today_count(user) < cfg.free_scans_per_day)
        sub.is_free = free
        if free:
            sub.fee_inr, reason = 0, "free_scan"
        else:
            sub.fee_inr, sub.fee_breakdown, sub.status, reason = fee, breakdown, Submission.Status.PAYMENT, None
    else:
        sub.is_free, sub.fee_inr, reason = True, 0, "free_mode"
    sub.save()
    if reason:
        gate.unlock_scan(sub, reason)     # the ONLY way a scan starts; a paid document waits for its payment
    return sub
