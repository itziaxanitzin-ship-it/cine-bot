"""Punto de entrada: un proceso que corre siempre (Railway worker o tu PC).

Cada vuelta: escucha botones de Telegram (long polling, ~20 s) y luego revisa el reloj
(propuestas por expirar, siguiente ciclo horario).
"""
import logging
import os
import sys
import time

from dotenv import load_dotenv

from src.http_utils import safe_err
from src.pipeline import Pipeline
from src.settings import BASE_DIR, data_dir, load_settings
from src.storage import Store
from src.telegram_api import Telegram, TelegramError

log = logging.getLogger("bot")


def main() -> int:
    load_dotenv(os.path.join(BASE_DIR, ".env"))
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    missing = [k for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY") if not os.getenv(k, "").strip()]
    if missing:
        log.error("Faltan variables de entorno: %s", ", ".join(missing))
        return 1

    settings = load_settings()
    store = Store(os.path.join(data_dir(), "history.db"))
    tg = Telegram(os.environ["TELEGRAM_BOT_TOKEN"].strip(), os.environ["TELEGRAM_CHAT_ID"].strip())
    pipeline = Pipeline(store, tg, settings, data_dir=data_dir())

    try:
        tg.delete_webhook()  # getUpdates no funciona si hubiera un webhook activo
        tg.send_message(f"🟢 Bot en línea. Buscaré noticias cada {settings.interval_minutes} min "
                        f"({settings.active_start_hour}:00–{settings.active_end_hour}:00, {settings.timezone}). "
                        "Escribe /ahora para probar.", parse_mode=None)
    except TelegramError as err:
        log.error("No pude hablar con Telegram al iniciar (¿token o chat id incorrectos?): %s", safe_err(err))
        return 1

    offset: int | None = None
    while True:
        try:
            for upd in tg.get_updates(offset, timeout=20):
                offset = upd["update_id"] + 1
                try:
                    pipeline.handle_update(upd)
                except Exception as err:  # noqa: BLE001 - un evento malo no tumba el bot
                    log.error("Error procesando un evento: %s", safe_err(err))
        except TelegramError as err:
            # 409 = hay otra copia del bot leyendo (p. ej. tu PC y Railway a la vez)
            log.warning("getUpdates falló: %s", err)
            time.sleep(15 if err.code == 409 else 5)
        try:
            pipeline.tick()
        except Exception as err:  # noqa: BLE001
            log.error("Error en el reloj: %s", safe_err(err))
            time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
