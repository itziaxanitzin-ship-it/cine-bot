"""Detecta titulares que cuentan la misma noticia (distintos medios, distinta URL)."""
import re

_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "will", "has", "have", "are", "was", "its",
    "new", "after", "about", "into", "over", "who", "what", "his", "her", "their", "says", "say",
    "los", "las", "una", "uno", "del", "con", "por", "para", "que", "sus",
}


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9áéíóúñü]+", title.lower())
    return {w for w in words if len(w) >= 3 and w not in _STOP}


def is_similar(a: str, b: str, threshold: float = 0.6, min_common: int = 3) -> bool:
    """Coeficiente de solapamiento: comunes / el más corto. Exige al menos `min_common` palabras en común."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    common = len(ta & tb)
    return common >= min_common and common / min(len(ta), len(tb)) >= threshold


def drop_similar(items: list[dict], known_titles: list[str], key: str = "title") -> list[dict]:
    """Quita los items parecidos a `known_titles` o a otro item ya aceptado (respeta el orden recibido)."""
    kept: list[dict] = []
    seen_titles = list(known_titles)
    for it in items:
        if any(is_similar(it[key], t) for t in seen_titles):
            continue
        kept.append(it)
        seen_titles.append(it[key])
    return kept
