"""Orquestación: proponer opciones -> elegir (botón o automático) -> generar y enviar el post."""
import html
import json
import logging
import os
import shutil
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from src import gemini
from src.http_utils import safe_err
from src.image_finder import download_best_image
from src.pillow_renderer import render_post
from src.rss_fetcher import fetch_candidates
from src.settings import BASE_DIR, Settings
from src.storage import Store
from src.telegram_api import EMPTY_KEYBOARD, Telegram, TelegramError, options_keyboard

log = logging.getLogger(__name__)
ALERT_COOLDOWN_S = 30 * 60
HELP = ("🎬 <b>Bot de noticias de cine</b>\n"
        "Cada hora te mando 5 opciones. Toca un número para elegir; si no eliges a tiempo, elijo la #1.\n\n"
        "/ahora — buscar opciones ahora mismo\n/ayuda — este mensaje")


def format_options_message(items: list[dict], header: str) -> str:
    lines = [header, ""]
    for it in items:
        link = html.escape(it["link"], quote=True)
        lines.append(f"<b>{it['position']}.</b> {html.escape(it['titulo_es'])}")
        resumen = html.escape(it.get("resumen_es", ""))
        lines.append(f"<i>{html.escape(it['source'])}</i> · <a href=\"{link}\">ver nota</a>")
        if resumen:
            lines.append(resumen)
        lines.append("")
    return "\n".join(lines).strip()


def build_caption(caption: str, link: str) -> str:
    full = caption.strip()
    return f"{full}\n\nFuente: {link}" if link else full


class Pipeline:
    def __init__(self, store: Store, tg: Telegram, settings: Settings, *, data_dir: str,
                 base_dir: str = BASE_DIR, clock=time.time, fetch=fetch_candidates,
                 options_fn=gemini.propose_options, writer_fn=gemini.write_post,
                 image_fn=download_best_image, render_fn=render_post):
        self.store, self.tg, self.s = store, tg, settings
        self.data_dir, self.base_dir, self.clock = data_dir, base_dir, clock
        self.fetch, self.options_fn, self.writer_fn = fetch, options_fn, writer_fn
        self.image_fn, self.render_fn = image_fn, render_fn

    # ------------------------------------------------------------ utilidades
    def _alert(self, key: str, text: str) -> None:
        """Avisa por Telegram de un fallo, como máximo una vez cada 30 min por tipo."""
        now = self.clock()
        if now - float(self.store.kv_get(f"alert:{key}", "0")) < ALERT_COOLDOWN_S:
            return
        self.store.kv_set(f"alert:{key}", str(now))
        try:
            self.tg.send_message(text, parse_mode=None)
        except TelegramError as err:
            log.error("No pude enviar la alerta: %s", safe_err(err))

    def _edit(self, prop: dict, items: list[dict], header: str) -> None:
        if not prop.get("message_id"):
            return
        try:
            self.tg.edit_message_text(prop["message_id"], format_options_message(items, header), EMPTY_KEYBOARD)
        except TelegramError as err:
            log.warning("No pude editar el mensaje de opciones: %s", safe_err(err))

    # ------------------------------------------------------------ 1. proponer
    def due_for_run(self, now: float) -> bool:
        hour = datetime.fromtimestamp(now, ZoneInfo(self.s.timezone)).hour
        if not self.s.active_start_hour <= hour < self.s.active_end_hour:
            return False
        if self.store.open_proposals():
            return False
        return now - float(self.store.kv_get("last_run", "0")) >= self.s.interval_minutes * 60

    def propose(self) -> int | None:
        cands = self.fetch(os.path.join(self.base_dir, "config", "feeds.yaml"), self.store)
        if not cands:
            log.info("No hay noticias nuevas por ahora.")
            return None
        options = self.options_fn(cands, self.s.options_count)
        items = [{**cands[o["index"]], "titulo_es": o["titulo_es"], "resumen_es": o["resumen_es"]}
                 for o in options]
        pid = self.store.create_proposal(items, self.s.choice_timeout_minutes * 60, self.clock())
        try:
            view = [{**it, "position": i} for i, it in enumerate(items, 1)]
            header = (f"📰 <b>Opciones de las {datetime.fromtimestamp(self.clock(), ZoneInfo(self.s.timezone)):%H:%M}</b>"
                      f" — elige en {self.s.choice_timeout_minutes} min o elijo la #1")
            msg = self.tg.send_message(format_options_message(view, header), options_keyboard(pid, len(items)))
            self.store.set_message_id(pid, msg["message_id"])
        except Exception:
            self.store.abort_proposal(pid)  # que esas noticias puedan proponerse de nuevo
            raise
        log.info("Propuesta %d enviada con %d opciones.", pid, len(items))
        return pid

    def run_cycle(self, force: bool = False) -> None:
        if force and self.store.open_proposals():
            self.tg.send_message("Ya hay opciones abiertas arriba 👆 Elige una primero.", parse_mode=None)
            return
        self.store.kv_set("last_run", str(self.clock()))  # primero: un fallo no provoca bucles de reintento
        try:
            self.propose()
        except Exception as err:  # noqa: BLE001
            log.error("Falló el ciclo de propuesta: %s", safe_err(err))
            self._alert("propose", f"⚠️ No pude buscar noticias: {safe_err(err)}")

    # ------------------------------------------------------------ 2. elegir
    def resolve(self, pid: int, pos: int | None, by: str = "user") -> bool:
        prop = self.store.get_proposal(pid)
        if not prop or not self.store.claim_proposal(pid, "done"):
            return False  # ya resuelta (doble toque, o el temporizador llegó primero)
        items = self.store.proposal_items(pid)
        if pos is None:
            for it in items:
                self.store.set_status(it["link"], "rejected")
            self._edit(prop, items, "🚫 Descartadas. En la próxima hora habrá nuevas opciones.")
            return True
        pos = pos if 1 <= pos <= len(items) else 1
        chosen = items[pos - 1]
        for it in items:
            if it["position"] != pos:
                self.store.set_status(it["link"], "rejected", only_if="proposed")
        header = (f"✅ Elegiste la #{pos}" if by == "user"
                  else f"⏱ No elegiste a tiempo: elegí yo la #{pos}")
        self._edit(prop, items, header + " · generando imagen…")
        self.produce(chosen)
        return True

    # ------------------------------------------------------------ 3. producir
    def produce(self, article: dict) -> None:
        url = article["link"]
        self.store.set_status(url, "chosen")
        self.store.bump_attempts(url)
        try:
            post, used_fallback = self.writer_fn(article)
            job_dir = os.path.join(self.data_dir, "output", datetime.now().strftime("%Y%m%d_%H%M%S"))
            os.makedirs(job_dir, exist_ok=True)
            raw = self.image_fn(post["query_imagen"], article.get("image_url", ""),
                                os.path.join(job_dir, "raw_image.jpg"), url)
            final = os.path.join(job_dir, "post_final.jpg")
            self.render_fn(badge=post["badge"], titulo_blanco=post["titulo_blanco"],
                           titulo_amarillo=post["titulo_amarillo"], image_path=raw, output_jpg=final)
            with open(os.path.join(job_dir, "job.json"), "w", encoding="utf-8") as f:
                json.dump({"article": {k: article.get(k) for k in ("link", "title", "source", "summary")},
                           "post": post, "fallback": used_fallback}, f, ensure_ascii=False, indent=2)

            full = build_caption(post["caption"], url)
            if len(full) <= 1024:
                self.tg.send_photo(final, full)
            else:  # el límite de Telegram para pies de foto es 1024: el texto completo va en otro mensaje
                self.tg.send_photo(final, "📰 " + article.get("titulo_es", article["title"])[:200])
                self.tg.send_message(full, parse_mode=None)
            if not raw:
                self.tg.send_message("⚠️ No encontré foto para esta noticia (fondo liso). "
                                     "Puedes cambiarla antes de publicar.", parse_mode=None)
            if used_fallback:
                self.tg.send_message("⚠️ Gemini no respondió bien; usé una versión básica del texto. "
                                     "Revísalo antes de publicar.", parse_mode=None)
            self.store.set_status(url, "sent")
            self._prune_output()
            log.info("Post enviado: %s", article["title"][:80])
        except Exception as err:  # noqa: BLE001
            self.store.set_status(url, "failed")
            log.error("Falló la generación del post: %s", safe_err(err))
            self._alert("produce", f"❌ No pude generar el post de «{article['title'][:80]}»: {safe_err(err)}\n"
                                   "Escribe /ahora para recibir nuevas opciones.")

    def _prune_output(self) -> None:
        root = os.path.join(self.data_dir, "output")
        try:
            dirs = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
            for old in dirs[:-self.s.keep_output_jobs]:
                shutil.rmtree(os.path.join(root, old), ignore_errors=True)
        except OSError:
            pass

    # ------------------------------------------------------------ eventos
    def handle_update(self, upd: dict) -> None:
        if "callback_query" in upd:
            self._handle_callback(upd["callback_query"])
        elif "message" in upd:
            self._handle_message(upd["message"])

    def _authorized(self, chat_id) -> bool:
        return str(chat_id) == self.tg.chat_id

    def _handle_callback(self, cq: dict) -> None:
        chat_id = (cq.get("message") or {}).get("chat", {}).get("id")
        if not self._authorized(chat_id):
            log.warning("Botón de un chat no autorizado ignorado.")
            return
        parts = (cq.get("data") or "").split(":")
        if len(parts) != 3 or parts[0] != "p" or not parts[1].isdigit():
            return
        pid = int(parts[1])
        pos = None if parts[2] == "x" else int(parts[2]) if parts[2].isdigit() else 1
        prop = self.store.get_proposal(pid)
        try:
            self.tg.answer_callback(cq["id"], "👍 Listo" if prop and prop["state"] == "open"
                                    else "Esta ronda ya se resolvió")
        except TelegramError as err:
            log.warning("answerCallbackQuery falló: %s", safe_err(err))
        self.resolve(pid, pos, by="user")

    def _handle_message(self, msg: dict) -> None:
        if not self._authorized((msg.get("chat") or {}).get("id")):
            return
        if self.clock() - msg.get("date", 0) > 300:
            return  # mensajes viejos reentregados tras un reinicio
        text = (msg.get("text") or "").strip().lower()
        if text.startswith("/ahora"):
            self.run_cycle(force=True)
        elif text.startswith(("/start", "/ayuda")):
            self.tg.send_message(HELP)

    # ------------------------------------------------------------ reloj
    def tick(self) -> None:
        now = self.clock()
        for prop in self.store.open_proposals():
            if now < prop["deadline_ts"]:
                continue
            if now - prop["deadline_ts"] > self.s.stale_after_minutes * 60:
                if self.store.claim_proposal(prop["id"], "stale"):
                    self._edit(prop, self.store.proposal_items(prop["id"]),
                               "⌛ Expiró sin elegir (el bot estuvo apagado). No publiqué nada.")
                continue
            self.resolve(prop["id"], 1, by="auto")
        if self.due_for_run(now):
            self.run_cycle()