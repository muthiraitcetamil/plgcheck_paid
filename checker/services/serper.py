"""Thin client for https://serper.dev (Google Search API)."""
import time

import requests

SEARCH_URL = "https://google.serper.dev/search"
ACCOUNT_URL = "https://google.serper.dev/account"


class SerperError(Exception):
    pass


class SerperAuthError(SerperError):
    """Invalid / missing API key."""


class SerperCreditsError(SerperError):
    """Out of credits."""


def build_query(words, quoted=True, max_words=22):
    """words: a list of words (or a sentence). quoted=True asks for the exact phrase, False for a keyword search."""
    if isinstance(words, str):
        words = words.replace('"', " ").split()
    text = " ".join(words[:max_words])
    return '"' + text + '"' if quoted else text


def search(api_key, query, num=10, gl="in", timeout=20, retries=2):
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
    payload = {"q": query, "num": num, "gl": gl}
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.post(SEARCH_URL, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            last = SerperError(f"Network error: {exc}")
            time.sleep(1.5 * (attempt + 1))
            continue
        if r.status_code in (401, 403):
            raise SerperAuthError("Serper rejected the API key (invalid or disabled).")
        if r.status_code == 400 and "credit" in r.text.lower():
            raise SerperCreditsError("Serper account is out of credits.")
        if r.status_code == 429 or r.status_code >= 500:
            last = SerperError(f"Serper temporary error {r.status_code}")
            time.sleep(2 * (attempt + 1))
            continue
        if not r.ok:
            raise SerperError(f"Serper error {r.status_code}: {r.text[:200]}")
        return r.json()
    raise last or SerperError("Serper request failed")


def test_key(api_key):
    """1-credit ping. Returns a dict for the admin UI."""
    if not api_key:
        return {"ok": False, "message": "No API key provided."}
    try:
        data = search(api_key, "test", num=1, retries=0, timeout=15)
    except SerperError as exc:
        return {"ok": False, "message": str(exc)}
    result = {"ok": True, "message": "Key is valid.", "credits_used": data.get("credits", 1)}
    try:  # balance endpoint - best effort, ignore failures
        r = requests.get(ACCOUNT_URL, headers={"X-API-KEY": api_key}, timeout=10)
        if r.ok:
            balance = r.json().get("balance")
            if balance is not None:
                result["balance"] = balance
                result["message"] = f"Key is valid. Remaining credits: {balance}"
    except requests.RequestException:
        pass
    return result
