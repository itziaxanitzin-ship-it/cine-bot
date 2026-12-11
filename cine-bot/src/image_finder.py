"""Descarga la mejor imagen disponible, probando en orden:
1) TMDb (solo si hay TMDB_API_KEY)  2) la imagen que trae el RSS  3) la imagen principal (og:image) de la nota
4) Wikipedia (sin clave): foto de la película/serie/persona mencionada. Uso no comercial.
Cada fuente deja en el log por qué se descartó, para saber cuál falla.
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
        if article_url:
            log.info("Nota de Google News: no se puede sacar su foto desde el enlace.")
        return ""
    try:
        r = request_with_retry("GET", article_url, headers=HEADERS, timeout=15, tries=2)
    except requests.RequestException as err:
        log.info("No pude abrir la nota para buscar su imagen: %s", safe_err(err))
        return ""
    if not r.ok:
        log.info("La nota respondió HTTP %s al buscar su imagen (el sitio puede bloquear bots).", r.status_code)
        return ""
    img = extract_og_image(r.text, article_url)
    if not img:
        log.info("La nota abrió bien pero no trae og:image.")
    return img


WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_HEADERS = {"User-Agent": "CineBot/1.0 (bot personal de noticias; uso no comercial)"}
_BAD_IMG = re.compile(r"(logo|flag|icon|symbol|\.svg)", re.IGNORECASE)
_TITLE_STOP = {
    "the", "a", "an", "new", "first", "says", "say", "said", "is", "are", "was", "will", "has", "have", "how",
    "why", "what", "after", "exclusive", "he", "she", "it", "they", "his", "her", "their", "found", "out",
    "about", "on", "in", "for", "to", "with", "at", "by", "from", "and", "or", "of", "as", "that", "this",
    "reveals", "confirms", "joins", "casting", "cast", "role", "movie", "film", "series", "trailer",
    "rumor", "leak", "reportedly", "just", "gets", "get", "sets", "set", "make", "makes", "dark", "darkest",
}


def guess_queries(query_imagen: str, title: str) -> list[str]:
    """Consultas para Wikipedia: la de Gemini y, además, nombres propios del titular (rachas de palabras
    con mayúscula, cortadas en palabras vacías como 'Says', 'He', 'About')."""
    queries: list[str] = []
    if query_imagen.strip():
        queries.append(query_imagen.strip())
    run: list[str] = []

    def flush() -> None:
        phrase = " ".join(run).strip(" .,:;’'\"“”‘")
        if len(phrase) >= 4 and phrase not in queries:
            queries.append(phrase)
        run.clear()

    for raw in re.split(r"\s+", title or ""):
        word = raw.strip(".,:;!?\"“”‘’()[]")
        if word and word[0].isupper() and word.lower().replace("'s", "") not in _TITLE_STOP:
            run.append(word.replace("’s", "").replace("'s", ""))
            if len(run) == 3:
                flush()
        else:
            flush()
    flush()
    return queries[:4]


def _search_wikipedia_image(query: str) -> str:
    """Imagen principal del artículo de Wikipedia que mejor coincide (sin clave de API)."""
    if not query:
        return ""
    try:
        resp = request_with_retry(
            "GET", WIKI_API, headers=WIKI_HEADERS, timeout=15, tries=2,
            params={"action": "query", "format": "json", "generator": "search", "gsrsearch": query,
                    "gsrlimit": 3, "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 1280})
    except requests.RequestException as err:
        log.info("Wikipedia falló: %s", safe_err(err))
        return ""
    if not resp.ok:
        log.info("Wikipedia respondió HTTP %s", resp.status_code)
        return ""
    try:
        pages = list((resp.json().get("query") or {}).get("pages", {}).values())
    except ValueError:
        return ""
    for page in sorted(pages, key=lambda p: p.get("index", 99)):  # primero el resultado más relevante
        src = (page.get("thumbnail") or {}).get("source", "")
        if src and not _BAD_IMG.search(src):
            return src
    log.info("Wikipedia: sin imagen útil para %r", query)
    return ""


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


def _try_download(origin: str, url: str, dest_path: str) -> bool:
    try:
        r = request_with_retry("GET", url, headers=HEADERS, timeout=20, tries=2)
    except requests.RequestException as err:
        log.info("Imagen %s: no se pudo descargar (%s)", origin, safe_err(err))
        return False
    if not r.ok or not r.headers.get("content-type", "").startswith("image/"):
        log.info("Imagen %s: respuesta no válida (HTTP %s)", origin, r.status_code)
        return False
    if not _usable(r.content):
        return False
    with open(dest_path, "wb") as f:
        f.write(r.content)
    log.info("Imagen tomada de %s", origin)
    return True


def download_best_image(query_imagen: str, rss_image_url: str, dest_path: str, article_url: str = "",
                        title: str = "") -> str:
    """Devuelve la ruta de la imagen descargada, o "" si ninguna fuente sirvió."""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    tmdb_key = os.getenv("TMDB_API_KEY", "").strip()

    # Cada fuente es perezosa: solo se consulta si las anteriores no dieron imagen.
    sources = []
    if tmdb_key:
        sources.append(("TMDb", lambda: _search_tmdb_image(query_imagen, tmdb_key)))
    sources.append(("RSS", lambda: rss_image_url))
    sources.append(("nota (og:image)", lambda: _og_image_from_article(article_url)))

    def wikipedia() -> str:
        for q in guess_queries(query_imagen, title):
            url = _search_wikipedia_image(q)
            if url:
                log.info("Wikipedia: usé la consulta %r", q)
                return url
        return ""
    sources.append(("Wikipedia", wikipedia))

    for origin, get_url in sources:
        url = get_url()
        if not url:
            log.info("Imagen %s: no hay candidata", origin)
            continue
        if _try_download(origin, url, dest_path):
            return dest_path
    log.warning("Sin imagen para esta noticia (probé: %s).", ", ".join(o for o, _ in sources))
    return ""