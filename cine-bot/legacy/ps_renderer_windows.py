import json
import os
import time
import win32com.client


def _connect_photoshop(max_wait_sec: int = 45):
    """Conecta con Photoshop (y espera si se está abriendo desde cero)."""
    deadline = time.time() + max_wait_sec
    last_err = None
    while time.time() < deadline:
        try:
            ps = win32com.client.Dispatch("Photoshop.Application")
            # Evita diálogos modales durante la automatización (DialogModes.NO = 3)
            ps.DisplayDialogs = 3
            ps.DoJavaScript("1 + 1;")
            return ps
        except Exception as err:
            last_err = err
            time.sleep(3)
    raise RuntimeError(f"Photoshop no respondió a tiempo tras {max_wait_sec}s: {last_err}")


def render_post(
    badge: str,
    titulo_blanco: str,
    titulo_amarillo: str,
    image_path: str,
    output_jpg: str,
    output_psd: str | None = None,
) -> str:
    """Genera el post 1080x1080 en Photoshop usando la conexión COM."""
    os.makedirs(os.path.dirname(output_jpg), exist_ok=True)
    datos = {
        "badge": badge.upper(),
        "titulo_blanco": titulo_blanco.upper(),
        "titulo_amarillo": titulo_amarillo.upper(),
        "imagen_path": image_path.replace("\\", "/") if image_path else "",
        "salida_jpg": output_jpg.replace("\\", "/"),
        "salida_psd": output_psd.replace("\\", "/") if output_psd else "",
    }

    jsx = f"""
#target photoshop
var datos = {json.dumps(datos, ensure_ascii=False)};

var prevUnits = app.preferences.rulerUnits;
app.preferences.rulerUnits = Units.PIXELS;

try {{
    var W = 1080;
    var H = 1080;
    var doc = app.documents.add(W, H, 72, "Post_Cine", NewDocumentMode.RGB, DocumentFill.TRANSPARENT);

    function colorRGB(r, g, b) {{
        var c = new SolidColor();
        c.rgb.red = r; c.rgb.green = g; c.rgb.blue = b;
        return c;
    }}

    function rectSelection(x1, y1, x2, y2) {{
        doc.selection.select([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]);
    }}

    var fondo = doc.artLayers.add();
    fondo.name = "FONDO_BASE";
    doc.selection.selectAll();
    doc.selection.fill(colorRGB(18, 22, 30));
    doc.selection.deselect();

    if (datos.imagen_path !== "") {{
        var imgFile = new File(datos.imagen_path);
        if (imgFile.exists) {{
            var imgDoc = app.open(imgFile);
            if (imgDoc.mode !== DocumentMode.RGB) {{
                imgDoc.changeMode(ChangeMode.RGB);
            }}
            imgDoc.flatten();
            var iw = imgDoc.width.as("px");
            var ih = imgDoc.height.as("px");
            var scale = Math.max(W / iw, H / ih);
            imgDoc.resizeImage(UnitValue(iw * scale, "px"), UnitValue(ih * scale, "px"), 72, ResampleMethod.BICUBIC);
            imgDoc.selection.selectAll();
            imgDoc.selection.copy();
            imgDoc.close(SaveOptions.DONOTSAVECHANGES);

            app.activeDocument = doc;
            var fotoLayer = doc.paste();
            fotoLayer.name = "FOTO_FONDO";

            // Asegura escala 'cover' exacta y centrado perfecto sobre el lienzo 1080x1080
            var b = fotoLayer.bounds;
            var lw = b[2].as("px") - b[0].as("px");
            var lh = b[3].as("px") - b[1].as("px");
            if (lw > 0 && lh > 0) {{
                var fitPct = Math.max(W / lw, H / lh) * 100;
                if (Math.abs(fitPct - 100) > 0.5) {{
                    fotoLayer.resize(fitPct, fitPct, AnchorPosition.MIDDLECENTER);
                }}
                b = fotoLayer.bounds;
                lw = b[2].as("px") - b[0].as("px");
                lh = b[3].as("px") - b[1].as("px");
                var dx = (W / 2) - (b[0].as("px") + lw / 2);
                var dy = (H / 2) - (b[1].as("px") + lh / 2);
                fotoLayer.translate(dx, dy);
            }}
        }}
    }}

    var grad = doc.artLayers.add();
    grad.name = "OVERLAY_OSCURO";
    rectSelection(0, 540, W, H);
    doc.selection.feather(140);
    doc.selection.fill(colorRGB(0, 0, 0));
    doc.selection.deselect();
    grad.opacity = 88;

    var badgeBg = doc.artLayers.add();
    badgeBg.name = "BADGE_FONDO";
    rectSelection(65, 65, 380, 125);
    doc.selection.fill(colorRGB(215, 25, 25));
    doc.selection.deselect();

    var badgeTxt = doc.artLayers.add();
    badgeTxt.kind = LayerKind.TEXT;
    badgeTxt.name = "BADGE_TEXTO";
    var bt = badgeTxt.textItem;
    bt.contents = datos.badge;
    bt.font = "Impact";
    bt.size = 32;
    bt.color = colorRGB(255, 255, 255);
    bt.position = [85, 108];

    var t1 = doc.artLayers.add();
    t1.kind = LayerKind.TEXT;
    t1.name = "TITULAR_BLANCO";
    var ti1 = t1.textItem;
    ti1.kind = TextType.PARAGRAPHTEXT;
    ti1.width = 950;
    ti1.height = 140;
    ti1.position = [65, 760];
    ti1.contents = datos.titulo_blanco;
    ti1.font = "Impact";
    ti1.size = 76;
    ti1.leading = 78;
    ti1.color = colorRGB(255, 255, 255);

    var t2 = doc.artLayers.add();
    t2.kind = LayerKind.TEXT;
    t2.name = "TITULAR_AMARILLO";
    var ti2 = t2.textItem;
    ti2.kind = TextType.PARAGRAPHTEXT;
    ti2.width = 950;
    ti2.height = 170;
    ti2.position = [65, 845];
    ti2.contents = datos.titulo_amarillo;
    ti2.font = "Impact";
    ti2.size = 76;
    ti2.leading = 78;
    ti2.color = colorRGB(255, 210, 0);

    var barra = doc.artLayers.add();
    barra.name = "BARRA_ROJA";
    rectSelection(65, 1015, 220, 1027);
    doc.selection.fill(colorRGB(215, 25, 25));
    doc.selection.deselect();

    if (datos.salida_psd !== "") {{
        var psdOpts = new PhotoshopSaveOptions();
        psdOpts.layers = true;
        doc.saveAs(new File(datos.salida_psd), psdOpts, true);
    }}

    var jpgOpts = new JPEGSaveOptions();
    jpgOpts.quality = 10;
    doc.saveAs(new File(datos.salida_jpg), jpgOpts, true);
    doc.close(SaveOptions.DONOTSAVECHANGES);

    "OK";
}} finally {{
    app.preferences.rulerUnits = prevUnits;
}}
"""

    ps = _connect_photoshop()
    return ps.DoJavaScript(jsx)
