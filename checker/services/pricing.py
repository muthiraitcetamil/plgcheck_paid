"""Fee calculation (what the student pays) and internal search-cost bookkeeping (admin only)."""
import math
from decimal import Decimal

D = Decimal


def api_cost_usd(queries, cfg):
    return (D(queries) * cfg.cost_per_query_usd).quantize(D("0.00001"))


def api_cost_inr(queries, cfg):
    return (D(queries) * cfg.cost_per_query_usd * cfg.usd_to_inr).quantize(D("0.01"))


def calculate_fee(pages, is_revision, overlap_percent, cfg):
    """base fee + pages x price per page; revisions that keep enough of the old text get a discount;
    clamped to the minimum / maximum and rounded up to a whole rupee. Uses only local numbers (pages), never
    the search cost, so the price is known before anything is searched."""
    gross = cfg.base_fee_inr + D(pages) * cfg.price_per_page_inr
    discount = D(0)
    if is_revision and overlap_percent is not None and D(str(overlap_percent)) >= cfg.revision_min_overlap_percent:
        discount = gross * cfg.revision_discount_percent / D(100)
    net = gross - discount
    total = min(max(net, cfg.min_price_inr), cfg.max_price_inr)
    total = D(math.ceil(total)).quantize(D("0.01"))
    q = lambda v: str(D(v).quantize(D("0.01")))  # noqa
    return total, {"pages": pages, "base_fee": q(cfg.base_fee_inr), "per_page": q(cfg.price_per_page_inr),
                   "gross": q(gross), "revision_discount": q(discount), "total": str(total)}
