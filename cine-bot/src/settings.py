"""Configuración: ajustes del ciclo (config/settings.yaml) y carpeta de datos."""
import os
from dataclasses import dataclass, fields

import yaml

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass(frozen=True)
class Settings:
    interval_minutes: int = 60          # cada cuánto se proponen noticias
    choice_timeout_minutes: int = 5     # tiempo para elegir antes de que elija el bot
    options_count: int = 5              # cuántas opciones se muestran
    stale_after_minutes: int = 15       # si el bot estuvo apagado más que esto, no auto-elige
    timezone: str = "America/Mexico_City"
    active_start_hour: int = 7          # horario activo: start <= hora < end (hora local)
    active_end_hour: int = 23
    keep_output_jobs: int = 50          # cuántas carpetas de imágenes se conservan


def load_settings(path: str | None = None) -> Settings:
    path = path or os.path.join(BASE_DIR, "config", "settings.yaml")
    data: dict = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    valid = {f.name for f in fields(Settings)}
    return Settings(**{k: v for k, v in data.items() if k in valid})


def data_dir() -> str:
    """Carpeta persistente. En Railway apunta al Volume (DATA_DIR=/data)."""
    return os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "data")
