"""The scan engine.

1. The text is cut into search units (a long sentence, or a group of short lines) and searched, many at a time.
2. Pages that look relevant are downloaded and the student's WHOLE text is compared word by word with the WHOLE page,
   so text copied from a page scores ~100%, not just the ~15 words a search snippet shows.
3. Units already covered by a downloaded page are not searched again (saves search credits and time).
4. Long documents are searched at evenly spread places, up to the admin's "max web searches" limit.
5. Pages that can't be downloaded (login walls etc.) fall back to the search snippet.
"""
import logging
import re
import threading
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from urllib.parse import urlparse

from django.utils import timezone

from checker.models import ApiUsage, Match, Submission, SystemSettings
from . import fx, matching as M, pages, pricing, serper
from .text import plan

logger = logging.getLogger(__name__)

WORKERS = 20            # web searches running at the same time
FIRST_ROUND = 6         # the first round is small: one good source often covers the whole document
MAX_PAGES = 25          # most web pages downloaded per scan
FETCH_PER_ROUND = 10
SKIP_COVERED = 0.8      # a unit this covered by downloaded pages is not searched
EVIDENCE_WORDS = 4      # a search result must share this many words with the unit to be downloaded


def _domain(url):
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def spread_order(m):
    """0..m-1 ordered so any prefix is spread evenly over the whole range (bit-reversal order)."""
    bits = max(1, (m - 1).bit_length())
    out = []
    for k in range(1 << bits):
        r = int(format(k, "0%db" % bits)[::-1], 2)
        if r < m:
            out.append(r)
    return out


_SPLIT = re.compile(r"\.\.\.|\u2026")


def token_overlap(unit_words, res):
    """Longest run of words the unit shares with a search result's snippet / title: (length, start in unit)."""
    best = (0, 0)
    n = len(unit_words)
    for frag in _SPLIT.split(res.get("snippet") or "") + [res.get("title") or ""]:
        fw = M.words_of(frag)
        if len(fw) < 2:
            continue
        m = SequenceMatcher(None, unit_words, fw, autojunk=False).find_longest_match(0, n, 0, len(fw))
        if m.size > best[0]:
            best = (m.size, m.a)
    return best


def run_scan(submission_id, full=False):
    if not Submission.objects.filter(pk=submission_id, scan_unlocked=True).exists():
        logger.warning("Scan of submission %s refused: not paid for / not approved.", submission_id)
        return                                       # THE LOCK: no search ever runs for a locked document
    cfg = SystemSettings.load()
    if not cfg.serper_api_key:
        # No API key yet: the document stays queued and starts by itself once an admin saves a key.
        _wait_for_key(submission_id, "No API key is set yet. This document starts automatically when an admin adds one.")
        return
    if not full:
        # Claim the document so two workers (or a worker and the cron job) never scan it twice.
        claimed = Submission.objects.filter(pk=submission_id, status=Submission.Status.QUEUED,
                                            scan_unlocked=True).update(
            status=Submission.Status.PROCESSING, started_at=timezone.now(), progress=3)
        if not claimed:
            return
    sub = Submission.objects.select_related("parent").get(pk=submission_id)
    fx.ensure_fresh_async()   # keeps the dollar rate current for the cost reports without making the scan wait
    try:
        _run(sub, cfg, full)
    except (serper.SerperAuthError, serper.SerperCreditsError) as exc:
        if full:
            _fail(sub, str(exc))                     # an admin re-run: show the problem clearly
        else:
            _wait_for_key(sub.pk, str(exc))          # bad key / no credits: wait, restart when the key is fixed
    except serper.SerperError as exc:
        _fail(sub, str(exc))
    except Exception as exc:  # noqa
        logger.exception("Scan crashed for submission %s", submission_id)
        _fail(sub, f"Unexpected error: {exc}")


def _wait_for_key(submission_id, message):
    Submission.objects.filter(pk=submission_id).update(
        status=Submission.Status.QUEUED, needs_key=True, error_message=message[:500], progress=0)


def _fail(sub, message):
    sub.status = Submission.Status.FAILED
    sub.needs_key = False
    sub.error_message = message
    sub.save(update_fields=["status", "needs_key", "error_message"])


def _run(sub, cfg, full):
    key = cfg.serper_api_key  # read fresh from DB on every scan: no restart needed after key change
    if not key:
        raise serper.SerperError("Serper API key is not configured. Add it in the admin panel.")

    sub.status = Submission.Status.PROCESSING
    sub.error_message = ""
    sub.needs_key = False
    sub.started_at = timezone.now()
    sub.save(update_fields=["status", "error_message", "needs_key", "started_at"])
    last_progress = [0]

    def progress(value):
        value = min(99, int(value))
        if value >= last_progress[0] + 2:
            last_progress[0] = value
            Submission.objects.filter(pk=sub.pk).update(progress=value)

    parent = sub.parent if (sub.parent and sub.parent.status == Submission.Status.COMPLETED and not full) else None
    p = plan(sub.text, sub, parent, full)
    text, sents, cut, quotes, units = sub.text, p["sents"], p["cut"], p["quotes"], p["units"]
    sub.matches.all().delete()

    # the student's words, and which of them may count (not in the bibliography, not in quotes if excluded)
    toks = M.tokenize(text)
    norm = [t[0] for t in toks]
    starts = [t[1] for t in toks]
    ends = [t[2] for t in toks]
    nt = len(toks)
    min_words = min(p["min_words"], max(nt, 1))          # a text shorter than the minimum is matched as a whole
    n = M.window(nt)
    allowed = [starts[i] < cut and not (sub.exclude_quotes and any(qs <= starts[i] and ends[i] <= qe for qs, qe in quotes))
               for i in range(nt)]
    index = M.DocIndex(norm, n)
    sent_range = [(bisect_left(starts, st), bisect_left(starts, en)) for st, en, _ in sents]
    unit_range = [(sent_range[u["sents"][0]][0], sent_range[u["sents"][-1]][1]) for u in units]

    cand = {}            # url -> {"title", "snippet", "score", "ok"}  pages worth downloading
    attempted = set()
    page_cov = {}        # url -> student word positions that also appear on the page
    covered = set()
    snippet_hits = []    # (url, first_word, last_word) from search snippets (fallback)

    def note(url, title, snippet, score, ok):
        c = cand.setdefault(url, {"title": title or "", "snippet": snippet or "", "score": 0, "ok": False})
        c["score"] += score
        c["ok"] = c["ok"] or ok
        if title and not c["title"]:
            c["title"] = title

    def fetch_round():
        todo = [u for u in sorted(cand, key=lambda u: -cand[u]["score"])
                if u not in attempted and cand[u]["ok"] and not pages.skip_fetch(u)]
        todo = todo[:min(FETCH_PER_ROUND, MAX_PAGES - len(attempted))]
        if not todo:
            return False
        with ThreadPoolExecutor(max_workers=FETCH_PER_ROUND) as ex:
            texts = list(ex.map(pages.fetch_text, todo))
        for url, page_text in zip(todo, texts):
            attempted.add(url)
            if not page_text:
                continue
            cov = M.long_runs(index.covered(M.words_of(page_text)), min(min_words, nt), allowed)
            if cov:
                page_cov[url] = cov
                covered.update(cov)
        return True

    def share_covered(k):
        lo, hi = unit_range[k]
        return 1.0 if hi <= lo else sum(1 for t in range(lo, hi) if t in covered) / (hi - lo)

    # revision: the pages found for the previous version are compared again (free, no search credits)
    if parent:
        for m in parent.matches.all():
            note(m.url, m.title, m.snippet, m.words + EVIDENCE_WORDS, True)
        while fetch_round():
            pass
    progress(8)

    # search the units many at a time; skip units the downloaded pages already cover
    budget = max(1, cfg.max_queries_per_scan)
    queries, errors, fatal = 0, 0, []
    stop = threading.Event()

    def query(k):
        if stop.is_set():
            return None
        lo, hi = unit_range[k]
        return serper.search(key, serper.build_query(norm[lo:hi], quoted=units[k]["quoted"]))

    wanted = set(p["to_scan"])
    order = [k for k in spread_order(len(units)) if k in wanted]
    pending = [k for k in order if unit_range[k][1] - unit_range[k][0] >= 2 and share_covered(k) < SKIP_COVERED]
    planned = max(1, min(len(pending), budget))
    size = FIRST_ROUND
    while pending and queries + errors < budget:
        batch, pending = pending[:min(size, budget - queries - errors)], pending[min(size, budget - queries - errors):]
        size = WORKERS
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = [(k, ex.submit(query, k)) for k in batch]
            for k, fut in futs:
                try:
                    data = fut.result()
                except (serper.SerperAuthError, serper.SerperCreditsError) as exc:
                    fatal.append(exc)
                    stop.set()
                    continue
                except serper.SerperError:
                    errors += 1
                    continue
                if data is None:
                    continue
                queries += 1
                lo, hi = unit_range[k]
                uw = norm[lo:hi]
                need = min(EVIDENCE_WORDS, len(uw))
                for res in data.get("organic", []):
                    url = res.get("link") or ""
                    if not url:
                        continue
                    size_, at = token_overlap(uw, res)
                    note(url, res.get("title"), res.get("snippet"), size_, size_ >= need)
                    if size_ >= min(min_words, len(uw)):
                        snippet_hits.append((url, lo + at, lo + at + size_ - 1))
        if fatal:
            raise fatal[0]
        fetch_round()
        pending = [k for k in pending if share_covered(k) < SKIP_COVERED]
        progress(8 + 80 * min(1.0, (queries + errors) / planned))
    if queries + errors and errors > (queries + errors) / 2:
        raise serper.SerperError("Too many search requests failed. Please re-run the scan.")
    while fetch_round():                       # pages found late that still have room to be downloaded
        pass
    progress(92)

    # give every copied word to ONE source: the page that explains the most words wins it
    assigned = [None] * nt
    for url in sorted(page_cov, key=lambda u: -len(page_cov[u])):
        for i in page_cov[url]:
            if assigned[i] is None:
                assigned[i] = url
    for url, a, b in snippet_hits:             # fallback for pages that could not be downloaded
        if url in page_cov:
            continue
        idx = range(a, b + 1)
        if all(allowed[k] and assigned[k] is None for k in idx):
            for k in idx:
                assigned[k] = url
    if parent and p["reused"]:                 # unchanged sentences whose old source can't be downloaded now
        old = {}
        for m in parent.matches.all():
            old.setdefault(m.sentence_index, []).append(m)
        for i, (pi, pstart) in p["reused"]:
            st, en, _ = sents[i]
            for m in old.get(pi, []):
                if m.url in page_cov:
                    continue
                s0, e0 = min(st + (m.start_pos - pstart), en), min(st + (m.end_pos - pstart), en)
                a, b = bisect_left(starts, s0), bisect_left(starts, e0) - 1
                idx = range(a, b + 1)
                if b >= a and all(allowed[k] and assigned[k] is None for k in idx):
                    for k in idx:
                        assigned[k] = m.url

    sent_starts = [st for st, _e, _b in sents]
    frag_min = min(min_words, max(3, min_words // 2), nt) if nt else 1
    matches, i = [], 0
    while i < nt:
        if assigned[i] is None:
            i += 1
            continue
        j = i
        while j + 1 < nt and assigned[j + 1] == assigned[i]:
            j += 1
        if j - i + 1 >= frag_min:
            url, s0, e0 = assigned[i], starts[i], ends[j]
            info = cand.get(url, {})
            matches.append(Match(submission=sub, sentence_index=max(bisect_right(sent_starts, s0) - 1, 0),
                                 start_pos=s0, end_pos=e0, words=len(text[s0:e0].split()), url=url[:1000],
                                 domain=_domain(url)[:255], title=(info.get("title") or "")[:500],
                                 snippet=info.get("snippet") or ""))
        i = j + 1

    matched_words = sum(m.words for m in matches)
    total = p["total_words"]
    similarity = min(100.0, round(matched_words / total * 100, 1)) if total else 0.0

    cite = {}
    for m in matches:                           # source numbers by first appearance in the text
        m.citation_no = cite.setdefault(m.url, len(cite) + 1)
    Match.objects.bulk_create(matches)

    if queries:
        ApiUsage.objects.create(submission=sub, queries=queries,
                                cost_usd=pricing.api_cost_usd(queries, cfg),
                                cost_inr=pricing.api_cost_inr(queries, cfg))

    sub.counted_words = total
    sub.similarity_percent = similarity
    sub.status = Submission.Status.COMPLETED
    sub.progress = 100
    sub.completed_at = timezone.now()
    sub.save(update_fields=["counted_words", "similarity_percent", "status", "progress", "completed_at"])
    from accounts.emails import send_scan_complete
    send_scan_complete(sub)
