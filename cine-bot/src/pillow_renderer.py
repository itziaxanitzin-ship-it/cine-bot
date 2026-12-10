"""Genera el post 1080x1080 con Pillow (sin Photoshop).

Comparar con un post ya generado (no gasta tokens ni envía nada):
    python -m src.pillow_renderer output\\20261208_120000
"""
import json
import math
import os
import sys
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont, ImageOps

W = H = 1080
FONDO = (18, 22, 30)
ROJO = (215, 25, 25)
BLANCO = (255, 255, 255)
AMARILLO = (255, 210, 0)

MARGEN = 65
ANCHO_TEXTO = 950
BASE_ULTIMA_LINEA = 985  # línea base del último renglón, arriba de la barra roja

# Orden de búsqueda: tu impact.ttf (si la pones en "fonts") -> Impact del sistema -> Anton incluida
# (Anton es libre, licencia OFL, y se parece mucho a Impact; así funciona en cualquier servidor).
_FONTS = os.path.join(os.path.dirname(__file__), "..", "fonts")
FUENTES = [
    os.path.join(_FONTS, "impact.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "impact.ttf"),
    "/Library/Fonts/Impact.ttf",
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    os.path.join(_FONTS, "Anton-Regular.ttf"),
]


@lru_cache(maxsize=64)
def _fuente(size: int):
    for ruta in FUENTES:
        if os.path.exists(ruta):
            return ImageFont.truetype(ruta, size)
    raise RuntimeError("No se encontró ninguna fuente (falta fonts/Anton-Regular.ttf).")


def _partir(texto: str, fuente, ancho: int) -> list[str]:
    lineas: list[str] = []
    for palabra in texto.split():
        prueba = f"{lineas[-1]} {palabra}" if lineas else palabra
        if lineas and fuente.getlength(prueba) <= ancho:
            lineas[-1] = prueba
        else:
            lineas.append(palabra)
    return lineas


def _ajustar_titulares(blanco: str, amarillo: str):
    """Reduce la letra hasta que cada titular quepa en máximo 2 renglones."""
    for size in range(76, 29, -2):
        fuente = _fuente(size)
        bloques = [_partir(t, fuente, ANCHO_TEXTO) for t in (blanco, amarillo)]
        if all(
            len(b) <= 2 and all(fuente.getlength(l) <= ANCHO_TEXTO for l in b)
            for b in bloques
        ):
            return fuente, size, bloques[0], bloques[1]
    raise ValueError("El titular es demasiado largo para el diseño.")


def _fondo(image_path: str) -> Image.Image:
    if image_path and os.path.exists(image_path):
        try:
            with Image.open(image_path) as img:
                img = ImageOps.exif_transpose(img).convert("RGBA")
            base = Image.new("RGBA", img.size, FONDO + (255,))
            base.alpha_composite(img)
            # "cover" como en la versión de Photoshop: llena el cuadrado recortando lo que sobre
            return ImageOps.fit(base, (W, H), Image.Resampling.LANCZOS, centering=(0.5, 0.35))
        except OSError as err:
            print(f"   Imagen dañada o no compatible, uso fondo base: {err}")
    return Image.new("RGBA", (W, H), FONDO + (255,))


def _oscurecer(lienzo: Image.Image) -> None:
    """Degradado negro en la mitad inferior (imita el feather de Photoshop)."""
    columna = Image.new("L", (1, H))
    for y in range(H):
        mezcla = 0.5 * (1 + math.erf((y - 540) / (80 * math.sqrt(2))))
        columna.putpixel((0, y), round(255 * 0.88 * mezcla))
    capa = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    capa.putalpha(columna.resize((W, H)))
    lienzo.alpha_composite(capa)


def render_post(
    badge: str,
    titulo_blanco: str,
    titulo_amarillo: str,
    image_path: str,
    output_jpg: str,
    output_psd: str | None = None,  # se ignora: Pillow no crea PSD
) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(output_jpg)), exist_ok=True)
    lienzo = _fondo(image_path)
    _oscurecer(lienzo)
    d = ImageDraw.Draw(lienzo)

    # Etiqueta: la caja crece con el texto
    badge = " ".join(badge.upper().split())
    size = 32
    f_badge = _fuente(size)
    while f_badge.getlength(badge) > ANCHO_TEXTO - 40 and size > 16:
        size -= 2
        f_badge = _fuente(size)
    derecha = max(380, 85 + f_badge.getlength(badge) + 20)
    d.rectangle([MARGEN, 65, derecha, 125], fill=ROJO)
    d.text((85, 108), badge, font=f_badge, fill=BLANCO, anchor="ls")

    # Titulares apilados de abajo hacia arriba para que nunca se enciman
    fuente, size, blancas, amarillas = _ajustar_titulares(
        titulo_blanco.upper(), titulo_amarillo.upper()
    )
    renglones = [(l, BLANCO) for l in blancas] + [(l, AMARILLO) for l in amarillas]
    interlinea = round(size * 1.08)
    y = BASE_ULTIMA_LINEA - interlinea * (len(renglones) - 1)
    for texto, color in renglones:
        d.text((MARGEN, y), texto, font=fuente, fill=color, anchor="ls")
        y += interlinea

    d.rectangle([MARGEN, 1015, 220, 1027], fill=ROJO)
    lienzo.convert("RGB").save(output_jpg, "JPEG", quality=92)
    return "OK"


if __name__ == "__main__":
    carpeta = sys.argv[1]
    with open(os.path.join(carpeta, "job.json"), encoding="utf-8") as f:
        ai = json.load(f)["ai"]
    salida = os.path.join(carpeta, "post_pillow.jpg")
    render_post(
        ai["badge"],
        ai["titulo_blanco"],
        ai["titulo_amarillo"],
        os.path.join(carpeta, "raw_image.jpg"),
        salida,
    )
    print(f"Creado: {salida}")