"""HTTP con reintentos y errores que no filtran claves."""
import time
import traceback

import requests

RETRY_STATUS = {408, 429, 500, 502, 503, 504}


def safe_err(err: BaseException) -> str:
    """Describe un error SIN incluir URLs (pueden llevar tokens) y con el lugar donde ocurrió."""
    if isinstance(err, requests.RequestException):
        status = getattr(getattr(err, "response", None), "status_code", None)
        return f"{type(err).__name__}" + (f" (HTTP {status})" if status else "")
    where = ""
    frames = traceback.extract_tb(err.__traceback__)
    if frames:
        last = frames[-1]
        where = f" en {last.filename.split('/')[-1]}:{last.lineno}"
    return f"{type(err).__name__}: {err}{where}"


def request_with_retry(method: str, url: str, *, tries: int = 3, backoff: float = 2.0,
                       sleep=time.sleep, **kwargs) -> requests.Response:
    """Reintenta ante timeouts, errores de conexión y 429/5xx. Devuelve la última respuesta."""
    kwargs.setdefault("timeout", 30)
    for attempt in range(1, tries + 1):
        try:
            resp = requests.request(method, url, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == tries:
                raise
            sleep(backoff * attempt)
            continue
        if resp.status_code in RETRY_STATUS and attempt < tries:
            sleep(backoff * attempt)
            continue
        return resp
    raise RuntimeError("unreachable")
