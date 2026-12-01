"""Text extraction, cleaning, integrity checks, sentence splitting and scan planning."""
import io
import re
import unicodedata
from collections import Counter

ZERO_WIDTH = {
    "\u200b": "ZERO WIDTH SPACE",
    "\u2060": "WORD JOINER",
    "\ufeff": "ZERO WIDTH NO-BREAK SPACE / BOM",
    "\u200e": "LEFT-TO-RIGHT MARK",
    "\u200f": "RIGHT-TO-LEFT MARK",
    "\u00ad": "SOFT HYPHEN",
    "\u180e": "MONGOLIAN VOWEL SEPARATOR",
}

# Cyrillic / Greek look-alikes -> Latin
HOMOGLYPHS = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M", "\u041d": "H",
    "\u041e": "O", "\u0420": "P", "\u0421": "C", "\u0422": "T", "\u0425": "X",
    "\u03bf": "o", "\u03b1": "a", "\u03bd": "v", "\u03b9": "i",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0396": "Z", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u039f": "O", "\u03a1": "P", "\u03a4": "T",
    "\u03a7": "X",
}


# ------------------------------------------------------------------ extraction
def extract_text(fobj, ext, max_pages=None):
    """Returns (raw_text, page_count_or_None, extra_flags)."""
    extra = {}
    pages = None
    if ext == "pdf":
        from . import pdftext
        text, pages, _method = pdftext.extract_pdf(fobj, max_pages=max_pages)
    elif ext == "docx":
        text, hidden = _extract_docx(fobj)
        if hidden:
            extra["hidden_text"] = {"count": hidden,
                                    "note": "Hidden / white / 1pt text runs found in the DOCX file."}
    elif ext == "txt":
        data = fobj.read()
        for enc in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                text = data.decode(enc)
                break
            except UnicodeError:
                continue
        else:
            text = data.decode("utf-8", errors="ignore")
    else:
        raise ValueError("Unsupported file type")
    return text, pages, extra


def _extract_docx(fobj):
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document(fobj)
    hidden = [0]

    def para_text(p):
        out = []
        for run in p.runs:
            f = run.font
            is_hidden = bool(f.hidden)
            try:
                if f.color is not None and f.color.rgb == RGBColor(255, 255, 255):
                    is_hidden = True
            except Exception:
                pass
            if f.size is not None and f.size <= Pt(1):
                is_hidden = True
            if is_hidden:
                hidden[0] += len(run.text)
            out.append(run.text)
        return "".join(out)

    lines = [para_text(p) for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                lines.extend(para_text(p) for p in cell.paragraphs)
    return "\n".join(lines), hidden[0]


# ------------------------------------------------------------ cleaning + flags
def _script(ch):
    try:
        return unicodedata.name(ch).split()[0]
    except ValueError:
        return "UNKNOWN"


def clean_and_flag(raw):
    """Detect zero-width chars / homoglyph tricks, return (clean_text, flags)."""
    flags = {}
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")

    zw = Counter(ch for ch in raw if ch in ZERO_WIDTH)
    if zw:
        flags["zero_width"] = {"count": sum(zw.values()), "types": sorted({ZERO_WIDTH[c] for c in zw})}
    text = "".join(ch for ch in raw if ch not in ZERO_WIDTH)

    letters = [c for c in text if c.isalpha()]
    foreign = sum(1 for c in letters if _script(c) in ("CYRILLIC", "GREEK"))
    doc_is_foreign = bool(letters) and foreign / len(letters) > 0.3
    found = []

    def fix(m):
        word = m.group()
        alpha = [c for c in word if c.isalpha()]
        if not any(c in HOMOGLYPHS for c in alpha):
            return word
        mixed = len({_script(c) for c in alpha}) > 1
        lookalike_only = all(c in HOMOGLYPHS for c in alpha) and not doc_is_foreign
        if mixed or lookalike_only:
            found.append(word)
            return "".join(HOMOGLYPHS.get(c, c) for c in word)
        return word

    text = re.sub(r"\S+", fix, text)
    if found:
        flags["homoglyphs"] = {"count": len(found), "samples": found[:10]}

    text = re.sub(r"[ \t\u00a0\u2009\u202f]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, flags


# ------------------------------------------------------------------ sentences
_SENT_RE = re.compile(r"[^.!?\u0964\n]+(?:[.!?\u0964]+|\n|$)")
_QUOTE_RE = re.compile(r'"[^"\n]{15,}?"|\u201c[^\u201d\n]{15,}?\u201d|\u00ab[^\u00bb\n]{15,}?\u00bb')
_BIB_RE = re.compile(
    r"^\s*(?:references?|bibliography|works\s+cited|"
    r"நூல்\s*பட்டியல்|துணை\s*நூல்(?:கள்)?(?:\s*பட்டியல்)?|உசாத்துணை(?:\s*நூல்(?:கள்)?)?|"
    r"மேற்கோள்\s*நூல்(?:கள்)?|பார்வை\s*நூல்(?:கள்)?)\s*[:\uff1a]?\s*$",
    re.I | re.M,
)


def split_sentences(text):
    """List of (start, end, sentence) with offsets into `text`."""
    out = []
    for m in _SENT_RE.finditer(text):
        s = m.group()
        lead = len(s) - len(s.lstrip())
        body = s.strip()
        if body:
            out.append((m.start() + lead, m.start() + lead + len(body), body))
    return out


def norm(s):
    return re.sub(r"\s+", " ", s.lower()).strip(" .,;:!?\u0964\"'\u201c\u201d\u2018\u2019()-")


def exclusion_spans(text, cfg):
    cut = len(text)
    if cfg.exclude_bibliography:
        hits = [m for m in _BIB_RE.finditer(text) if m.start() > len(text) * 0.3]
        if hits:
            cut = hits[-1].start()
    quotes = []
    if cfg.exclude_quotes:
        quotes = [(m.start(), m.end()) for m in _QUOTE_RE.finditer(text[:cut])]
    return cut, quotes


def sentence_overlap(text, parent_text):
    a = [norm(s[2]) for s in split_sentences(text)]
    b = {norm(s[2]) for s in split_sentences(parent_text)}
    if not a:
        return 0.0, 0
    same = sum(1 for x in a if x in b)
    return round(same / len(a) * 100, 1), len(a) - same


UNIT_TARGET = 12   # short lines are searched together once they add up to this many words
UNIT_MIN = 5       # a lone short sentence needs this many words to be worth a search


def plan(text, cfg, parent=None, full=False):
    """Decide what to search. A long sentence is searched by itself (exact phrase); consecutive SHORT sentences or
    lines (a poem, a list) are grouped into one search so they are not skipped. Very short texts are searched as a
    whole. Returns units = [{"sents": [sentence indexes], "quoted": bool}] and to_scan = unit indexes that need a
    search (all of them, or only the ones containing new sentences when this is a revision)."""
    sents = split_sentences(text)
    cut, quotes = exclusion_spans(text, cfg)
    min_words = cfg.min_match_words if cfg.exclude_short_matches else 3

    pmap = {}
    if parent is not None and not full:
        for pi, (ps, _pe, pb) in enumerate(split_sentences(parent.text)):
            pmap.setdefault(norm(pb), (pi, ps))

    counted, entries, reused = [], [], []
    for i, (st, en, body) in enumerate(sents):
        if st >= cut:
            continue
        counted.append(i)
        in_quote = any(qs <= st and en <= qe for qs, qe in quotes)
        entries.append((i, len(body.split()), in_quote))
        if not in_quote and norm(body) in pmap:
            reused.append((i, pmap[norm(body)]))

    unit_min = min(UNIT_MIN, max(1, sum(w for _i, w, q in entries if not q)))
    units, cur, cur_w = [], [], 0

    def flush():
        nonlocal cur, cur_w
        if cur and cur_w >= unit_min:
            units.append({"sents": cur, "quoted": len(cur) == 1})
        cur, cur_w = [], 0

    for i, w, in_quote in entries:
        if in_quote:
            flush()
        elif w >= min_words:
            flush()
            units.append({"sents": [i], "quoted": True})
        else:
            cur.append(i)
            cur_w += w
            if cur_w >= UNIT_TARGET:
                flush()
    flush()

    known = {i for i, _ in reused}
    to_scan = [k for k, u in enumerate(units) if any(i not in known for i in u["sents"])]

    quoted_words = sum(len(text[a:b].split()) for a, b in quotes)
    total_words = max(len(text[:cut].split()) - quoted_words, 0)
    return {"sents": sents, "counted": counted, "units": units, "to_scan": to_scan, "reused": reused,
            "total_words": total_words, "quotes": quotes, "cut": cut, "min_words": min_words}


def detect_language(text):
    tamil = sum(1 for c in text if "\u0b80" <= c <= "\u0bff")
    latin = sum(1 for c in text if c.isascii() and c.isalpha())
    total = tamil + latin
    if not total:
        return "Unknown"
    share = tamil / total
    if share > 0.85:
        return "Tamil"
    if share < 0.15:
        return "English"
    return "Tamil + English"
