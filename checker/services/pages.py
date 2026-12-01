"""Downloads the web pages found by the search so the WHOLE page can be compared with the student's text
(search snippets only show ~15 words, which is why copied text used to score very low)."""
import io
import ipaddress
import logging
import re
import socket
from html import unescape
from urllib.parse import urljoin, urlparse

import requests

logger = logging.getLogger(__name__)

MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = (4, 8)                     # connect, read seconds
MAX_REDIRECTS = 5
ALLOW_PRIVATE = False                # only the tests switch this on
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PlagCheckBot/1.0)",
           "Accept": "text/html,application/xhtml+xml,text/plain,application/pdf;q=0.8,*/*;q=0.5",
           "Accept-Language": "ta,en;q=0.8"}
# Sites that hide their text behind a login: the search snippet is used for them instead.
SKIP_HOSTS = ("facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "youtu.be", "linkedin.com",
              "play.google.com", "tiktok.com", "pinterest.com")


def skip_fetch(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in SKIP_HOSTS)


def _public_host(host):
    """Never let a search result point this server at its own network."""
    if ALLOW_PRIVATE:
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


_BLOCKS = re.compile(r"<(script|style|noscript|svg|head|template|iframe)\b.*?</\1\s*>", re.I | re.S)
_COMMENTS = re.compile(r"<!--.*?-->", re.S)
_TAGS = re.compile(r"<[^>]+>")


def html_to_text(html):
    """Visible text of an HTML page. Plain patterns are many times faster than a full HTML parser."""
    html = _COMMENTS.sub(" ", _BLOCKS.sub(" ", html))
    return unescape(_TAGS.sub(" ", html))


def _decode(content, content_type):
    candidates = []
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I) or re.search(rb"charset=[\"']?([\w-]+)", content[:4096], re.I)
    if m:
        g = m.group(1)
        candidates.append(g.decode("ascii", "ignore") if isinstance(g, bytes) else g)
    candidates.append("utf-8")
    for enc in candidates:
        try:
            return content.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("utf-8", "replace")


def _download(url):
    """GET with manual redirects so every hop is checked. Returns (bytes, content_type) or None."""
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or not _public_host(parts.hostname):
            return None
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, stream=True, allow_redirects=False)
        if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
            url = urljoin(url, r.headers.get("Location", ""))
            r.close()
            continue
        if r.status_code != 200:
            r.close()
            return None
        data = b""
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) >= MAX_BYTES:
                break
        r.close()
        return data, r.headers.get("Content-Type", "")
    return None


def fetch_text(url):
    """Plain text of a web page / text file / PDF, or None when it can't be read."""
    try:
        got = _download(url)
        if not got:
            return None
        data, ctype = got
        low = (ctype or "").lower()
        if "pdf" in low or url.lower().split("?")[0].endswith(".pdf"):
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            return "\n".join((p.extract_text() or "") for p in reader.pages[:60])
        if "html" in low or "xml" in low or not low:
            return html_to_text(_decode(data, ctype))
        if low.startswith("text/"):
            return _decode(data, ctype)
        return None
    except Exception as exc:  # noqa - one unreachable site must never stop a scan
        logger.info("Could not read %s: %s", url, exc)
        return None
