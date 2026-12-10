"""Flujo completo con Telegram y Gemini simulados (el render con Pillow es real)."""
import os
from datetime import datetime, timezone

import pytest

from src.pillow_renderer import render_post
from src.pipeline import Pipeline
from src.settings import Settings
from src.storage import Store
from src.telegram_api import TelegramError

T0 = datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc).timestamp()  # 15:00 en Ciudad de México
CANDS = [{"source": f"Fuente{i}", "weight": 1, "title": f"Titular numero {i} distinto{i}", "summary": f"resumen {i}",
          "link": f"https://x.test/{i}", "image_url": "", "keyword_score": 10 - i} for i in range(8)]
POST = {"badge": "RUMOR DC", "titulo_blanco": "JAMES GUNN", "titulo_amarillo": "NUEVO TRAJE ÁÉÑ", "query_imagen": "",
        "caption": "hola #dc"}


class FakeTG:
    chat_id = "42"

    def __init__(self):
        self.sent, self.edits, self.photos, self.answers, self._id = [], [], [], [], 100
        self.fail_send = False

    def send_message(self, text, reply_markup=None, parse_mode="HTML"):
        if self.fail_send:
            raise TelegramError("sendMessage: HTTP 500")
        self._id += 1
        self.sent.append((text, reply_markup))
        return {"message_id": self._id}

    def edit_message_text(self, message_id, text, reply_markup=None):
        self.edits.append((message_id, text))

    def send_photo(self, path, caption=""):
        assert os.path.getsize(path) > 1000
        self.photos.append((path, caption))

    def answer_callback(self, cid, text=""):
        self.answers.append((cid, text))


@pytest.fixture
def env(tmp_path):
    clock = [T0]
    store = Store(str(tmp_path / "h.db"))
    tg = FakeTG()

    def fetch(path, db):
        return [c for c in CANDS if not db.has(c["link"])]

    def options(cands, n):
        return [{"index": i, "titulo_es": f"ES {cands[i]['title']}", "resumen_es": "r"} for i in range(min(n, len(cands)))]

    p = Pipeline(store, tg, Settings(), data_dir=str(tmp_path), base_dir=str(tmp_path), clock=lambda: clock[0],
                 fetch=fetch, options_fn=options, writer_fn=lambda a: (dict(POST), False),
                 image_fn=lambda q, u, d: "", render_fn=render_post)
    return p, store, tg, clock


def tap(p, pid, data, chat=42):
    p.handle_update({"callback_query": {"id": "cb", "data": f"p:{pid}:{data}", "message": {"chat": {"id": chat}}}})


def test_propose_sends_five_options_with_buttons(env):
    p, store, tg, _ = env
    pid = p.propose()
    text, markup = tg.sent[-1]
    assert text.count("<b>") >= 5 and "elijo la #1" in text
    assert markup.count("callback_data") == 6 and f"p:{pid}:5" in markup and f"p:{pid}:x" in markup
    assert store.get_proposal(pid)["message_id"] == 101


def test_user_choice_generates_one_post_and_double_tap_is_ignored(env):
    p, store, tg, _ = env
    pid = p.propose()
    tap(p, pid, 3)
    tap(p, pid, 3)
    tap(p, pid, 1)
    assert len(tg.photos) == 1
    assert "https://x.test/2" in tg.photos[0][1]            # la #3 es el índice 2
    assert store.article_status("https://x.test/2") == "sent"
    assert store.article_status("https://x.test/0") == "rejected"
    assert "Elegiste la #3" in tg.edits[0][1]


def test_auto_pick_first_after_timeout(env):
    p, store, tg, clock = env
    p.store.kv_set("last_run", str(T0))
    pid = p.propose()
    clock[0] = T0 + 4 * 60
    p.tick()
    assert not tg.photos
    clock[0] = T0 + 5 * 60 + 1
    p.tick()
    assert len(tg.photos) == 1 and "https://x.test/0" in tg.photos[0][1]
    assert "elegí yo la #1" in tg.edits[0][1]
    assert store.get_proposal(pid)["state"] == "done"


def test_stale_proposal_is_not_autopicked(env):
    p, store, tg, clock = env
    pid = p.propose()
    clock[0] = T0 + 60 * 60  # el bot estuvo apagado una hora
    p.store.kv_set("last_run", str(clock[0]))
    p.tick()
    assert not tg.photos and store.get_proposal(pid)["state"] == "stale"


def test_none_rejects_all_and_they_are_not_reproposed(env):
    p, store, tg, _ = env
    pid = p.propose()
    tap(p, pid, "x")
    assert not tg.photos and store.article_status("https://x.test/0") == "rejected"
    pid2 = p.propose()
    links = [i["link"] for i in store.proposal_items(pid2)]
    assert links == ["https://x.test/5", "https://x.test/6", "https://x.test/7"]


def test_unauthorized_chat_is_ignored(env):
    p, store, tg, _ = env
    pid = p.propose()
    tap(p, pid, 1, chat=999)
    assert not tg.photos and store.get_proposal(pid)["state"] == "open"


def test_send_failure_aborts_proposal_so_news_can_be_retried(env):
    p, store, tg, _ = env
    tg.fail_send = True
    with pytest.raises(TelegramError):
        p.propose()
    assert not store.has("https://x.test/0") and not store.open_proposals()


def test_render_failure_marks_failed_and_alerts_once(env):
    p, store, tg, _ = env
    p.render_fn = lambda **kw: (_ for _ in ()).throw(RuntimeError("boom"))
    pid = p.propose()
    tap(p, pid, 2)
    assert store.article_status("https://x.test/1") == "failed"
    assert any("No pude generar" in t for t, _ in tg.sent)
    assert not tg.photos


def test_fallback_text_adds_warning(env):
    p, store, tg, _ = env
    p.writer_fn = lambda a: (dict(POST), True)
    tap_pid = p.propose()
    tap(p, tap_pid, 1)
    assert len(tg.photos) == 1 and any("versión básica" in t for t, _ in tg.sent)


def test_long_caption_goes_in_separate_message(env):
    p, store, tg, _ = env
    p.writer_fn = lambda a: ({**POST, "caption": "x" * 900}, False)
    pid = p.propose()
    p.fetch = lambda path, db: []
    CANDS[0]["link"]  # noqa
    store.conn.execute("UPDATE proposal_items SET url=url || ?||? WHERE position=1", ("?", "q" * 300))
    store.conn.execute("UPDATE articles SET url=url || ?||? WHERE url='https://x.test/0'", ("?", "q" * 300))
    store.conn.commit()
    tap(p, pid, 1)
    assert len(tg.photos) == 1 and len(tg.photos[0][1]) <= 1024
    assert any(len(t) > 1024 for t, _ in tg.sent)


def test_due_for_run_rules(env):
    p, store, tg, clock = env
    assert p.due_for_run(T0)                                   # nunca ha corrido, 15:00 local
    store.kv_set("last_run", str(T0))
    assert not p.due_for_run(T0 + 59 * 60)
    assert p.due_for_run(T0 + 60 * 60)
    night = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc).timestamp()  # 02:00 local
    assert not p.due_for_run(night)
    store.create_proposal([{**CANDS[0], "titulo_es": "a", "resumen_es": "b"}], 300, T0)
    assert not p.due_for_run(T0 + 3 * 3600)                    # hay una propuesta abierta


def test_tick_runs_cycle_once_per_interval(env):
    p, store, tg, clock = env
    p.tick()
    assert len(tg.sent) == 1
    p.tick()
    assert len(tg.sent) == 1                                   # propuesta abierta: no manda otra
    clock[0] = T0 + 6 * 60
    p.tick()                                                   # auto-elige; aún no pasa la hora
    assert len(tg.photos) == 1 and not any("Opciones" in t for t, _ in tg.sent[1:])
    clock[0] = T0 + 61 * 60
    p.tick()
    assert sum("Opciones" in t for t, _ in tg.sent) == 2


def test_ahora_command_forces_a_cycle(env):
    p, store, tg, clock = env
    store.kv_set("last_run", str(T0))
    p.handle_update({"message": {"chat": {"id": 42}, "text": "/ahora", "date": T0}})
    assert any("Opciones" in t for t, _ in tg.sent)
