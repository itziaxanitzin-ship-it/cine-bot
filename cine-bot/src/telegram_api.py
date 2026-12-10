"""Cliente mínimo de la API de Telegram. Los errores NUNCA incluyen la URL (lleva el token)."""
import json

import requests

from src.http_utils import request_with_retry, safe_err

EMPTY_KEYBOARD = json.dumps({"inline_keyboard": []})


class TelegramError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def options_keyboard(proposal_id: int, n: int) -> str:
    numbers = [{"text": str(i), "callback_data": f"p:{proposal_id}:{i}"} for i in range(1, n + 1)]
    none_row = [{"text": "🚫 Ninguna", "callback_data": f"p:{proposal_id}:x"}]
    return json.dumps({"inline_keyboard": [numbers, none_row]})


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = str(chat_id)

    def _call(self, method: str, data: dict | None = None, files: dict | None = None,
              timeout: int = 30, tries: int = 2) -> dict | list | bool:
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        try:
            resp = request_with_retry("POST", url, data=data, files=files, timeout=timeout, tries=tries)
        except requests.RequestException as err:
            raise TelegramError(f"{method}: {safe_err(err)}") from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not resp.ok or not body.get("ok"):
            raise TelegramError(f"{method}: HTTP {resp.status_code} {body.get('description', '')}",
                                code=resp.status_code)
        return body["result"]

    def send_message(self, text: str, reply_markup: str | None = None, parse_mode: str | None = "HTML") -> dict:
        data = {"chat_id": self.chat_id, "text": text[:4096], "disable_web_page_preview": "true"}
        if parse_mode:
            data["parse_mode"] = parse_mode
        if reply_markup:
            data["reply_markup"] = reply_markup
        return self._call("sendMessage", data)

    def edit_message_text(self, message_id: int, text: str, reply_markup: str = EMPTY_KEYBOARD) -> None:
        data = {"chat_id": self.chat_id, "message_id": message_id, "text": text[:4096],
                "parse_mode": "HTML", "disable_web_page_preview": "true", "reply_markup": reply_markup}
        try:
            self._call("editMessageText", data)
        except TelegramError as err:
            if "not modified" not in str(err):
                raise

    def send_photo(self, path: str, caption: str = "") -> dict:
        with open(path, "rb") as f:
            content = f.read()  # en memoria, para poder reintentar sin perder el archivo
        data = {"chat_id": self.chat_id}
        if caption:
            data["caption"] = caption[:1024]
        return self._call("sendPhoto", data, files={"photo": ("post.jpg", content)}, timeout=60)

    def download_file(self, file_id: str, dest: str) -> None:
        info = self._call("getFile", {"file_id": file_id})
        url = f"https://api.telegram.org/file/bot{self.token}/{info['file_path']}"
        try:
            resp = request_with_retry("GET", url, timeout=60, tries=2)
        except requests.RequestException as err:
            raise TelegramError(f"descarga: {safe_err(err)}") from None
        if not resp.ok:
            raise TelegramError(f"descarga: HTTP {resp.status_code}", code=resp.status_code)
        with open(dest, "wb") as f:
            f.write(resp.content)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text}, tries=1)

    def delete_webhook(self) -> None:
        self._call("deleteWebhook", {"drop_pending_updates": "false"})

    def get_updates(self, offset: int | None, timeout: int = 20) -> list[dict]:
        data = {"timeout": timeout, "allowed_updates": json.dumps(["message", "callback_query"])}
        if offset is not None:
            data["offset"] = offset
        return self._call("getUpdates", data, timeout=timeout + 15, tries=1)  # type: ignore[return-value]
