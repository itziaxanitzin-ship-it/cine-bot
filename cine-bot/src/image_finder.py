"""Descarga la mejor imagen disponible (TMDb si hay clave; si no, la de la propia noticia)."""
import logging
import os
from io import BytesIO

import requests
from PIL import Image

from src.http_utils import request_with_retry, safe_err

log = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; CineBot/1.0)"}
MIN_WIDTH = 600  # por debajo de esto la imagen se vería pixelada en 1080x1080


def _search_tmdb_image(query: str, api_key: str) -> str:
    if not query or not api_key:
        return ""
    try:
        resp = request_with_retry(
            "GET", "https://api.themoviedb.org/3/search/multi",
            params={"api_key": api_key, "query": query, "language": "en-US"}, timeout=15, tries=2)
    except requests.RequestException as err:
        log.warning("TMDb falló: %s", safe_err(err))
        return ""
    if not resp.ok:
        return ""
    for item in resp.json().get("results") or []:
        path = item.get("backdrop_path") or item.get("poster_path") or item.get("profile_path")
        if path:
            return f"https://image.tmdb.org/t/p/w1280{path}"
    return ""


def _usable(content: bytes) -> bool:
    try:
        with Image.open(BytesIO(content)) as img:
            return img.width >= MIN_WIDTH
    except Exception:  # noqa: BLE001 - archivo que no es imagen válida
        return False


def download_best_image(query_imagen: str, rss_image_url: str, dest_path: str) -> str:
    urls = [u for u in (_search_tmdb_image(query_imagen, os.getenv("TMDB_API_KEY", "").strip()),
                        rss_image_url) if u]
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    for url in urls:
        try:
            r = request_with_retry("GET", url, headers=HEADERS, timeout=20, tries=2)
            if r.ok and r.headers.get("content-type", "").startswith("image/") and _usable(r.content):
                with open(dest_path, "wb") as f:
                    f.write(r.content)
                return dest_path
        except requests.RequestException as err:
            log.warning("No pude descargar una imagen: %s", safe_err(err))
    return ""
