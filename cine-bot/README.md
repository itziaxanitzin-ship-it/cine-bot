# 🎬 Bot de noticias de cine

Cada hora el bot te manda a Telegram **5 opciones de noticias** (título y resumen en español).
Tocas un número y te devuelve el post listo (imagen 1080×1080 + texto). Si no eliges en **5 minutos**,
elige la #1 y te manda ese post. Tú lo revisas y lo publicas a mano en Facebook/Instagram.

```
RSS (16 feeds, en paralelo) → quita repetidas → Gemini elige y traduce 5 opciones → Telegram con botones
                                                                                        │
                      tú tocas un número  ─────────────────────────────────────────────┤  (o pasan 5 min → elige la #1)
                                                                                        ▼
                                     Gemini redacta → imagen (TMDb/RSS) → Pillow dibuja el post → Telegram
```

## Comandos en Telegram
- `/ahora` — pide opciones en ese momento (sin esperar a la próxima hora)
- `/ayuda` — recordatorio

## Ajustes (`config/settings.yaml`)
Intervalo (60 min), tiempo para elegir (5 min), número de opciones, **horario activo** (por defecto 7:00–23:00
hora de Ciudad de México; pon `0` y `24` para que corra todo el día) y zona horaria.
Los feeds y las palabras prioritarias están en `config/feeds.yaml`.

---

## Paso 0 — Antes de subir nada: claves
1. Revoca el token del bot en @BotFather (`/revoke`) y crea una clave nueva de Gemini (ya lo hablamos).
2. Las claves **solo** van en `.env` (local) o en las Variables de Railway. Nunca en `.env.example`.

## Paso 1 — Probar en tu PC (opcional, 5 min)
```bash
python -m venv .venv
.venv\Scripts\activate            # en Mac: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # en Mac: cp .env.example .env   → rellénalo
python bot.py
```
Debe llegarte "🟢 Bot en línea". Escribe `/ahora`.
⚠️ **Desactiva la tarea programada vieja de Windows** (`AutomatizacionCine`) y no dejes el bot corriendo en tu PC
y en Railway a la vez: Telegram solo deja que una copia lo lea (verás errores 409).

## Paso 2 — Subirlo a GitHub (privado)
1. En github.com → **New repository** → nombre `cine-bot` → **Private** → sin README → Create.
2. En la carpeta del proyecto:
```bash
git init
git add .
git status          # ← revisa que NO aparezca ".env" ni la carpeta "data"
git commit -m "Bot de noticias de cine"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/cine-bot.git
git push -u origin main
```

## Paso 3 — Desplegar en Railway
1. railway.com → **New Project** → **Deploy from GitHub repo** → autoriza GitHub y elige `cine-bot`.
   Railway detecta el `Dockerfile` solo.
2. Servicio → pestaña **Variables** → agrega:
   `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TMDB_API_KEY` (opcional) y `DATA_DIR=/data`.
3. **Volume** (disco persistente): en el servicio, *Add Volume / Attach Volume* con **Mount path `/data`**.
   Sin esto, cada despliegue borra el historial y podrían repetirse noticias.
4. Deploy. En los *Logs* debe aparecer `Propuesta 1 enviada…` y en Telegram "🟢 Bot en línea".

Cada `git push` a `main` vuelve a desplegar solo.

**Costo:** Railway tiene un plan gratis y un periodo de prueba con $5 de crédito, y Hobby cuesta $5/mes con $5 de uso
incluido (datos de su página de precios al 10-dic-2026; pueden cambiar). Un bot en Python así de ligero debería consumir muy
poco, pero compruébalo en el panel de *Usage* la primera semana.

---

## Qué cambió respecto al prototipo
| Antes | Ahora |
|---|---|
| Photoshop por COM (solo Windows) | Pillow: corre en cualquier lado. Fuente Anton incluida (libre, parecida a Impact) |
| 1 noticia elegida por Gemini | 5 opciones con botones; auto-elección a los 5 min |
| Tarea de Windows cada 4 h | Proceso siempre activo, ciclo cada hora en horario activo |
| "Vista" = URL enviada al final | Estados por noticia (propuesta → elegida → enviada/fallida/descartada): un fallo ya no se reintenta en bucle gastando tokens |
| Si Gemini falla, se cae | Reintentos + respaldo: siempre te llegan opciones y siempre sale un post (con aviso) |
| Feeds en serie y sin timeout | En paralelo, con timeout; un feed caído no frena a los demás |
| Repetidas solo por URL | También por similitud de título (misma noticia de varios medios) |
| Claves en la URL y en los logs | Claves en headers; los errores nunca imprimen URLs ni tokens |
| Sin avisos de fallos | Alerta por Telegram si algo falla (máx. 1 cada 30 min por tipo) |

El código de Photoshop quedó en `legacy/` por si lo quieres para uso local en Windows (no se usa).
El render con Pillow llena el cuadrado con la foto (como hacía la versión de Photoshop); antes de este cambio dejaba bandas.

## Pruebas
```bash
pip install -r requirements-dev.txt
pytest
```
Cubren el flujo completo con Telegram y Gemini simulados (elegir, doble toque, expiración, "ninguna", fallos).

## Pendiente / límites conocidos
- **No se probó con Gemini, Telegram ni los feeds reales** (el entorno donde lo armé no tiene salida a esos sitios).
  Por eso el primer arranque conviene mirarlo con los logs abiertos.
- Las imágenes siguen siendo de TMDb o del medio de origen: revisa derechos de autor y la licencia comercial de TMDb
  si la página genera ingresos.
- Pensado para **un solo chat** (el tuyo). Para varios clientes hay que guardar configuración por cliente.
- Publicación automática en Instagram/Facebook (API de Meta) y texto completo de la nota (Firecrawl) quedan para después.
