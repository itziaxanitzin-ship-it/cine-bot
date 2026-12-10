"""Lee los feeds en paralelo (con timeout), filtra lo ya visto y lo repetido, y ordena por relevancia."""
import calendar
import html
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import feedparser
import requests
import yaml

from src.dedupe import drop_similar
from src.http_utils import safe_err

log = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; CineBot/1.0)"}


def _http_fetch(url: str) -> bytes:
    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return resp.content


def _extract_image_url(entry: Any) -> str:
    for key in ("media_content", "media_thumbnail"):
        for item in entry.get(key) or []:
            if item.get("url"):
                return item["url"]
    for enc in entry.get("enclosures") or []:
        if enc.get("type", "").startswith("image/") and enc.get("href"):
            return enc["href"]
    match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', entry.get("summary", "") or "", re.IGNORECASE)
    return html.unescape(match.group(1)) if match else ""


def _clean_html(text: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _clean_url(url: str) -> str:
    """Quita parámetros de rastreo para que la misma nota no parezca nueva."""
    url = re.sub(r"(?<=[?&])(utm_[a-z]+|fbclid|gclid)=[^&#]*&?", "", url)
    return url.rstrip("?&")


def _load_feed(feed_info: dict, fetch_fn: Callable[[str], bytes], per_feed: int) -> list[tuple[dict, Any]]:
    """Devuelve [(feed_info, entry), ...]. Un feed caído NO frena a los demás."""
    try:
        parsed = feedparser.parse(fetch_fn(feed_info["url"]))
        return [(feed_info, e) for e in parsed.entries[:per_feed]]
    except Exception as err:  # noqa: BLE001 - aislar fallos por feed
        log.warning("Feed '%s' falló: %s", feed_info.get("name", "?"), safe_err(err))
        return []


def fetch_candidates(config_path: str, db: Any, now: float | None = None,
                     fetch_fn: Callable[[str], bytes] | None = None) -> list[dict]:
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    feeds = cfg.get("feeds", [])
    priorities = [re.compile(r"\b" + re.escape(p.lower().strip()) + r"\b") for p in cfg.get("priorities", [])]
    now = time.time() if now is None else now
    cutoff_ts = now - float(cfg.get("max_age_hours", 24)) * 3600
    per_feed = int(cfg.get("max_items_per_feed", 12))
    max_total = int(cfg.get("max_candidates_for_ai", 20))
    fetch_fn = fetch_fn or _http_fetch

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda fi: _load_feed(fi, fetch_fn, per_feed), feeds))

    candidates: list[dict] = []
    seen_links: set[str] = set()
    for feed_info, entry in (pair for chunk in results for pair in chunk):
        link = _clean_url((entry.get("link") or "").strip())
        title = _clean_html(entry.get("title") or "")
        if not link or not title or link in seen_links or db.has(link):
            continue
        pub = entry.get("published_parsed") or entry.get("updated_parsed")
        if pub is None or calendar.timegm(pub) < cutoff_ts:
            continue
        seen_links.add(link)
        summary = _clean_html(entry.get("summary") or "")[:500]
        haystack = f"{title} {summary}".lower()
        weight = int(feed_info.get("weight", 1))
        candidates.append({
            "source": feed_info["name"].strip(),
            "weight": weight,
            "title": title,
            "summary": summary,
            "link": link,
            "image_url": _extract_image_url(entry),
            "keyword_score": weight * 2 + sum(1 for rx in priorities if rx.search(haystack)),
        })

    candidates.sort(key=lambda c: c["keyword_score"], reverse=True)
    candidates = drop_similar(candidates, db.recent_titles(now - 7 * 24 * 3600))
    return candidates[:max_total]
