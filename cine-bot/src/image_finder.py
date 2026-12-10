"""Descarga la mejor imagen disponible, probando en orden:
1) TMDb (si hay TMDB_API_KEY)  2) la imagen que trae el RSS  3) la imagen principal (og:image) de la propia nota.
"""
import html
import logging
import os
import re
from io import BytesIO
from urllib.parse import urljoin

import requests
from PIL import Image

from src.http_utils import request_with_retry, safe_err

log = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36"}
MIN_WIDTH = 400  # por debajo de esto se vería muy pixelada en 1080x1080
_META_RX = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)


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
        log.warning("TMDb respondió HTTP %s (¿clave inválida?)", resp.status_code)
        return ""
    for item in resp.json().get("results") or []:
        path = item.get("backdrop_path") or item.get("poster_path") or item.get("profile_path")
        if path:
            return f"https://image.tmdb.org/t/p/w1280{path}"
    return ""


def extract_og_image(page_html: str, base_url: str = "") -> str:
    """Busca <meta property="og:image" content="..."> (o twitter:image) sin importar el orden de atributos."""
    for tag in _META_RX.findall(page_html[:200_000]):
        low = tag.lower()
        if not re.search(r'(property|name)\s*=\s*["\'](og:image(:secure_url)?|twitter:image)["\']', low):
            continue
        m = re.search(r'content\s*=\s*["\']([^"\']+)["\']', tag, re.IGNORECASE)
        if m:
            return urljoin(base_url, html.unescape(m.group(1)).strip())
    return ""


def _og_image_from_article(article_url: str) -> str:
    if not article_url or "news.google.com" in article_url:  # ahí el og:image es un logo genérico
        return ""
    try:
        r = request_with_retry("GET", article_url, headers=HEADERS, timeout=15, tries=2)
    except requests.RequestException as err:
        log.info("No pude abrir la nota para buscar su imagen: %s", safe_err(err))
        return ""
    if not r.ok:
        log.info("La nota respondió HTTP %s al buscar su imagen (el sitio puede bloquear bots).", r.status_code)
        return ""
    return extract_og_image(r.text, article_url)


def _usable(content: bytes) -> bool:
    try:
        with Image.open(BytesIO(content)) as img:
            if img.width < MIN_WIDTH:
                log.info("Imagen descartada: muy pequeña (%dpx de ancho)", img.width)
                return False
            return True
    except Exception:  # noqa: BLE001 - archivo que no es imagen válida
        log.info("Imagen descartada: el archivo no es una imagen válida")
        return False


def download_best_image(query_imagen: str, rss_image_url: str, dest_path: str, article_url: str = "") -> str:
    candidates: list[tuple[str, str]] = []
    tmdb = _search_tmdb_image(query_imagen, os.getenv("TMDB_API_KEY", "").strip())
    if tmdb:
        candidates.append(("TMDb", tmdb))
    if rss_image_url:
        candidates.append(("RSS", rss_image_url))

    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    tried_og = False
    while True:
        for origin, url in candidates:
            try:
                r = request_with_retry("GET", url, headers=HEADERS, timeout=20, tries=2)
            except requests.RequestException as err:
                log.info("Imagen %s: no se pudo descargar (%s)", origin, safe_err(err))
                continue
            if not r.ok or not r.headers.get("content-type", "").startswith("image/"):
                log.info("Imagen %s: respuesta no válida (HTTP %s)", origin, r.status_code)
                continue
            if _usable(r.content):
                with open(dest_path, "wb") as f:
                    f.write(r.content)
                log.info("Imagen tomada de %s", origin)
                return dest_path
        if tried_og:
            break
        tried_og = True
        og = _og_image_from_article(article_url)  # último recurso: la foto principal de la nota
        candidates = [("nota (og:image)", og)] if og else []
        if not candidates:
            break
    log.warning("Sin imagen para esta noticia (TMDb=%s, RSS=%s).",
                "sí" if os.getenv("TMDB_API_KEY", "").strip() else "sin clave", "sí" if rss_image_url else "vacía")
    return ""