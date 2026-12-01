"""Word-by-word comparison of the student's text with the text of a web page.

Both texts are cut into words (citation marks like [1], punctuation, case, invisible characters and bare numbers
are ignored). Every run of 4 words (fewer for very short texts) that also appears on the page counts as copied;
neighbouring copied words join into one passage, and passages shorter than the minimum are ignored."""
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

N = 4                                              # words in one comparison unit (smaller for tiny texts)
_CITE = re.compile(r"\[\s*(?:\d{1,3}|[a-zA-Z])\s*\]")   # [1] [23] [a]
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_WORD = re.compile(r"\S+")


@lru_cache(maxsize=500000)
def _norm(raw):
    """Normalised word, or "" when the token is only punctuation / a number / a citation mark."""
    t = unicodedata.normalize("NFC", _CITE.sub("", raw).translate(_INVISIBLE))
    i, j = 0, len(t)
    while i < j and unicodedata.category(t[i])[0] in "PS":
        i += 1
    while j > i and unicodedata.category(t[j - 1])[0] in "PS":
        j -= 1
    w = t[i:j].lower()
    return w if any(ch.isalpha() for ch in w) else ""


def tokenize(text):
    """[(normalised_word, start, end)]"""
    out = []
    for m in _WORD.finditer(text):
        w = _norm(m.group())
        if w:
            out.append((w, m.start(), m.end()))
    return out


def words_of(text):
    return [w for w in map(_norm, _WORD.findall(text)) if w]


def window(word_count):
    """Comparison window: 4 words, or fewer when the whole text is shorter than that."""
    return max(1, min(N, word_count))


def grams(words, n=N):
    return [tuple(words[i:i + n]) for i in range(len(words) - n + 1)]


class DocIndex:
    """The student's text, indexed once so every downloaded page can be checked quickly."""

    def __init__(self, norm_words, n):
        self.n = n
        self.vocab = set(norm_words)
        self.pos = defaultdict(list)
        for i, g in enumerate(grams(norm_words, n)):
            self.pos[g].append(i)

    def covered(self, page_words):
        """Positions of the student's words that sit inside an n-word run also present on the page."""
        n, vocab, pos = self.n, self.vocab, self.pos
        out = set()
        for i in range(len(page_words) - n + 1):
            if page_words[i] not in vocab:          # most page words are irrelevant: skip without building a tuple
                continue
            hit = pos.get(tuple(page_words[i:i + n]))
            if hit:
                for p in hit:
                    out.update(range(p, p + n))
        return out


def runs(indices):
    """Sorted indices -> [(first, last)] of consecutive positions."""
    out, start, prev = [], None, None
    for i in sorted(indices):
        if start is None:
            start = prev = i
        elif i == prev + 1:
            prev = i
        else:
            out.append((start, prev))
            start = prev = i
    if start is not None:
        out.append((start, prev))
    return out


def long_runs(indices, min_run, allowed):
    """Keep only allowed positions that belong to a passage of at least `min_run` words."""
    keep = set()
    for a, b in runs(i for i in indices if allowed[i]):
        if b - a + 1 >= min_run:
            keep.update(range(a, b + 1))
    return keep
