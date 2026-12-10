import json
import os
import time
from email.utils import formatdate

import pytest
import requests

from src import gemini
from src.dedupe import is_similar
from src.http_utils import request_with_retry, safe_err
from src.pillow_renderer import render_post
from src.rss_fetcher import fetch_candidates
from src.storage import Store
from src.telegram_api import Telegram, TelegramError, options_keyboard


# ---------- dedupe
def test_same_story_different_outlets_is_similar():
    a = "'Avengers: Doomsday' Adds Iman Vellani as Ms. Marvel, Assembling Young Avengers Team"
    b = "Iman Vellani Joins Avengers: Doomsday as Ms. Marvel"
    assert is_similar(a, b)
    assert not is_similar(a, "Matt Reeves Signs Multi-Year First-Look Deal With Warner Bros. Pictures")
    assert not is_similar("Superman trailer", "Superman trailer")  # muy corto: no se fuerza


# ---------- storage
def test_claim_is_atomic_and_legacy_import(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE seen_articles (url TEXT PRIMARY KEY, title TEXT, created_at TEXT)")
    c.execute("INSERT INTO seen_articles VALUES ('https://old/1','Viejo','2026-12-10T16:10:50.814548+00:00')")
    c.commit(); c.close()
    s = Store(path)
    assert s.has("https://old/1") and s.article_status("https://old/1") == "sent"
    pid = s.create_proposal([{"link": "https://n/1", "title": "t", "source": "s"}], 300, 1000.0)
    assert s.claim_proposal(pid) is True and s.claim_proposal(pid) is False


# ---------- rss
def _rss(items):
    body = "".join(f"<item><title>{t}</title><link>{l}</link><description>{d}</description>"
                   f"<pubDate>{formatdate(ts)}</pubDate></item>" for t, l, d, ts in items)
    return f"<?xml version='1.0'?><rss version='2.0'><channel><title>x</title>{body}</channel></rss>".encode()


def test_fetch_candidates_filters_and_survives_a_broken_feed(tmp_path):
    cfg = tmp_path / "feeds.yaml"
    cfg.write_text("""
feeds:
  - {name: Bueno, url: http://bueno, weight: 3}
  - {name: Roto, url: http://roto, weight: 3}
priorities: [superman, trailer]
max_age_hours: 24
""", encoding="utf-8")
    now = time.time()
    xml = _rss([
        ("Superman trailer breaks records worldwide", "http://a/1", "<p>Big news</p>", now - 3600),
        ("Superman trailer smashes records worldwide today", "http://a/2", "dup", now - 3000),   # misma historia
        ("Old news from last week", "http://a/3", "x", now - 7 * 86400),                          # muy viejo
        ("Already posted story about Batman casting", "http://a/4", "x", now - 3600),             # ya visto
        ("Random unrelated film festival announcement", "http://a/5", "x", now - 600),
    ])

    def fetch(url):
        if "roto" in url:
            raise requests.ConnectionError("http://roto/secret-token")
        return xml

    db = Store(str(tmp_path / "h.db"))
    db.create_proposal([{"link": "http://a/4", "title": "Already posted story about Batman casting"}], 300, now)
    out = fetch_candidates(str(cfg), db, now=now, fetch_fn=fetch)
    assert [c["link"] for c in out] == ["http://a/1", "http://a/5"]
    assert out[0]["summary"] == "Big news" and out[0]["keyword_score"] == 6 + 2


# ---------- gemini
def test_validate_options_drops_bad_entries():
    raw = {"opciones": [{"index": 1, "titulo_es": "A", "resumen_es": "r"}, {"index": 1, "titulo_es": "dup"},
                        {"index": 99, "titulo_es": "fuera"}, {"index": "x", "titulo_es": "mal"},
                        {"index": 0, "titulo_es": ""}, {"index": 2, "titulo_es": "B"}]}
    assert [o["index"] for o in gemini.validate_options(raw, 5, 5)] == [1, 2]


def _cands(n):
    return [{"source": "s", "title": f"T{i}", "summary": f"S{i}"} for i in range(n)]


def test_options_fall_back_when_gemini_is_down():
    def boom(prompt, temperature=0.4):
        raise RuntimeError("503")
    out = gemini.propose_options(_cands(8), 5, call=boom)
    assert [o["index"] for o in out] == [0, 1, 2, 3, 4]


def test_options_are_topped_up_when_gemini_returns_too_few():
    out = gemini.propose_options(_cands(8), 5, call=lambda p, t=0.4: {"opciones": [{"index": 4, "titulo_es": "uno"}]})
    assert [o["index"] for o in out] == [4, 0, 1, 2, 3]


def test_write_post_validates_truncates_and_falls_back():
    raw = {"badge": "x" * 40, "titulo_blanco": "uno dos tres cuatro cinco", "titulo_amarillo": "a b c",
           "query_imagen": "Superman", "caption": "c" * 2000}
    post, fb = gemini.write_post({"title": "T"}, call=lambda p, t=0.5: raw)
    assert not fb and len(post["badge"]) == 18 and post["titulo_blanco"] == "UNO DOS TRES CUATRO" and len(post["caption"]) == 900

    def bad(p, t=0.5):
        return {"badge": "ok"}
    post, fb = gemini.write_post({"title": "Superman gets a new suit in trailer", "summary": "s", "source": "x"}, call=bad)
    assert fb and post["titulo_blanco"] == "SUPERMAN GETS A" and post["caption"]


# ---------- seguridad de logs
def test_errors_never_leak_urls_or_tokens():
    err = requests.ConnectionError("HTTPSConnectionPool: /bot111111:SECRET/sendPhoto")
    assert "SECRET" not in safe_err(err) and "bot" not in safe_err(err)


def test_telegram_errors_do_not_contain_token(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("https://api.telegram.org/botTOKEN123/sendMessage")
    monkeypatch.setattr("src.telegram_api.request_with_retry", boom)
    with pytest.raises(TelegramError) as e:
        Telegram("TOKEN123", "1").send_message("hola")
    assert "TOKEN123" not in str(e.value)


def test_retry_on_503_then_success(monkeypatch):
    calls = []

    class R:
        def __init__(self, c): self.status_code = c; self.ok = c < 400

    def fake(method, url, **kw):
        calls.append(1)
        return R(503 if len(calls) < 3 else 200)
    monkeypatch.setattr(requests, "request", fake)
    assert request_with_retry("GET", "http://x", sleep=lambda s: None).status_code == 200 and len(calls) == 3


def test_keyboard_shape():
    kb = json.loads(options_keyboard(7, 5))["inline_keyboard"]
    assert [b["callback_data"] for b in kb[0]] == [f"p:7:{i}" for i in range(1, 6)] and kb[1][0]["callback_data"] == "p:7:x"


# ---------- render (real)
@pytest.mark.parametrize("blanco,amarillo", [("JAMES GUNN REVELA", "EL NUEVO TRAJE DE SUPERMÁN"),
                                              ("ÚLTIMA", "NOTICIA DE ÑANDÚ ¿QUÉ PASÓ AHORA CON ESTO TAN LARGO")])
def test_render_makes_1080_jpeg(tmp_path, blanco, amarillo):
    from PIL import Image
    out = str(tmp_path / "o.jpg")
    render_post("RUMOR DC", blanco, amarillo, "", out)
    with Image.open(out) as im:
        assert im.size == (1080, 1080)
