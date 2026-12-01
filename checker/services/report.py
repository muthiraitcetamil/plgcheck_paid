"""Highlighted viewer, source table and the institutional PDF report."""
import base64
import hashlib
from io import BytesIO

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe


def render_highlighted(sub):
    text, out, pos = sub.text, [], 0
    for m in sub.matches.order_by("start_pos"):
        if m.start_pos < pos:
            continue
        out.append(str(escape(text[pos:m.start_pos])))
        out.append(str(format_html('<mark class="c{}" title="{}">{}</mark><sup class="cite">[{}]</sup>',
                                   m.citation_no % 6, m.domain, text[m.start_pos:m.end_pos], m.citation_no)))
        pos = m.end_pos
    out.append(str(escape(text[pos:])))
    return mark_safe("".join(out))


def source_table(sub):
    rows = {}
    for m in sub.matches.all():
        r = rows.setdefault(m.citation_no, {"n": m.citation_no, "url": m.url, "domain": m.domain,
                                            "title": m.title, "words": 0})
        r["words"] += m.words
    total = sub.counted_words or 1
    for r in rows.values():
        r["percent"] = round(r["words"] / total * 100, 1)
    return sorted(rows.values(), key=lambda r: -r["words"])


def band(pct):
    pct = pct or 0
    if pct < 15:
        return "low", "#1f8a4c", "Low similarity"
    if pct < 40:
        return "mid", "#c77d0a", "Moderate similarity"
    return "high", "#c0392b", "High similarity"


def build_pdf(sub):
    import qrcode
    from weasyprint import HTML

    verify_url = settings.SITE_URL.rstrip("/") + reverse("verify", args=[sub.verify_token])
    buf = BytesIO()
    qrcode.make(verify_url).save(buf, format="PNG")
    sim = sub.similarity_percent or 0
    key, color, label = band(sim)
    sources = source_table(sub)
    ctx = {
        "s": sub, "highlighted": render_highlighted(sub), "sources": sources, "top_sources": sources[:8],
        "sim": sim, "band_color": color, "band_label": label,
        "dash": round(339.29 * sim / 100, 2), "matched_sources": len(sources),
        "matched_words": sum(r["words"] for r in sources),
        "qr": base64.b64encode(buf.getvalue()).decode(), "verify_url": verify_url,
        "cert_id": f"TPC-{sub.pk:06d}-{sub.verify_token.hex[:8].upper()}",
        "sha": hashlib.sha256(sub.text.encode()).hexdigest(),
        "institution": settings.INSTITUTION_NAME, "issued": timezone.localtime(),
    }
    html = render_to_string("checker/report.html", ctx)
    return HTML(string=html, base_url=settings.SITE_URL).write_pdf()
