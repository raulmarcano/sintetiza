"""Recorre el alta de un documento como lo haría el operador en el frontal.

    python herramientas/demo_alta.py

Sube una factura PDF de ensayo y una foto JPG (con EXIF), marca campos, define una
regla de negocio y genera réplicas. Imprime el informe de verificación.
"""
from __future__ import annotations

import io
import json
import sys
import time
import zipfile
from pathlib import Path

from PIL import Image

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
MUESTRAS = RAIZ / "datos" / "muestras-ensayo"


def campo(lectura, nombre, texto, tipo=None):
    """Simula la selección de cajas: busca las palabras consecutivas que forman ``texto``."""
    palabras = lectura["paginas"][0]["palabras"]
    partes = texto.split()
    for i in range(len(palabras)):
        grupo = palabras[i:i + len(partes)]
        if [g["texto"] for g in grupo] == partes or palabras[i]["texto"] == texto:
            grupo = grupo if [g["texto"] for g in grupo] == partes else [palabras[i]]
            return {"nombre": nombre, "tipo": tipo or grupo[0]["tipo_sugerido"], "pagina": 0, "original": texto,
                    "formula": "", "tam": max(g["tam"] for g in grupo),
                    "bbox": [min(g["x0"] for g in grupo), min(g["top"] for g in grupo),
                             max(g["x1"] for g in grupo), max(g["bottom"] for g in grupo)]}
    raise LookupError(f"No se encuentra {texto!r}")


def principal():
    from fastapi.testclient import TestClient

    from app import verificar
    from app.main import app
    if not MUESTRAS.exists():
        from herramientas.muestras_proveedor import principal as crear
        crear(MUESTRAS)
    c = TestClient(app)
    testigos = json.loads((MUESTRAS / "testigos.json").read_text(encoding="utf-8"))
    numero, cliente, nif, direccion, _ = testigos["aliso-configuracion-1"]["personales"]

    # ---- PDF digital
    pdf = (MUESTRAS / "aliso-configuracion-1.pdf").read_bytes()
    r = c.post("/alta/muestras", files={"archivo": ("aliso-configuracion-1.pdf", pdf)}, follow_redirects=False)
    mid = r.headers["location"].rsplit("/", 1)[1]
    lec = c.get(f"/api/muestras/{mid}").json()["lectura"]
    fecha = next(w["texto"] for w in lec["paginas"][0]["palabras"] if w["tipo_sugerido"] == "fecha")
    campos = [campo(lec, "numero", numero), campo(lec, "fecha", fecha), campo(lec, "cliente", cliente, "persona"),
              campo(lec, "cliente_nif", nif), campo(lec, "direccion", direccion, "direccion"),
              # Regiones dibujadas: firma manuscrita con el nombre del firmante y sello.
              {"nombre": "firma", "tipo": "eliminar", "pagina": 0, "bbox": [50, 690, 300, 780], "original": ""},
              {"nombre": "sello", "tipo": "eliminar", "pagina": 0, "bbox": [215, 695, 315, 740], "original": ""}]
    print("Campos marcados:", [(x["nombre"], x["tipo"], x["original"]) for x in campos])
    g = c.post(f"/api/muestras/{mid}/plantilla", json={"campos": campos})
    guardada = g.json()
    print("Plantilla guardada, versión", guardada["version"], "· añadidos automáticamente:",
          [(x["nombre"], x["tipo"]) for x in guardada["campos"] if x.get("origen")])
    t = time.time()
    z = c.get(f"/alta/muestras/{mid}/generar", params={"cantidad": 10, "semilla": 7})
    print(f"10 réplicas PDF en {time.time() - t:.1f} s · {z.headers['x-verificacion']}")
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    inf = json.loads(zf.read("informe_verificacion.json"))
    print("Fondo saneado:", {k: v for k, v in inf["fondo"]["inventario"].items() if v})
    print("Testigos de valores originales en el fondo:", inf["fondo"]["testigos"] or "ninguno")
    print("Fallos por documento:", [d["fallos"] for d in inf["documentos"] if d["fallos"]] or "ninguno")
    salida = RAIZ / "datos" / "demo"
    salida.mkdir(parents=True, exist_ok=True)
    (salida / "replicas-pdf.zip").write_bytes(z.content)

    # ---- Foto (JPG con EXIF) de otra factura
    img = Image.fromarray(verificar.renderizar((MUESTRAS / "aliso-reservada.pdf").read_bytes(), 0, 150))
    exif = img.getexif()
    exif[0x010F] = "CamaraTestigo"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif, quality=90)
    t = time.time()
    r = c.post("/alta/muestras", files={"archivo": ("foto-factura.jpg", buf.getvalue())}, follow_redirects=False)
    mid2 = r.headers["location"].rsplit("/", 1)[1]
    lec2 = c.get(f"/api/muestras/{mid2}").json()["lectura"]
    print(f"\nFoto leída por OCR en {time.time() - t:.1f} s · {len(lec2['paginas'][0]['palabras'])} cajas · "
          f"EXIF en original: {lec2['exif_en_original']}")
    reservada = json.loads((MUESTRAS / "aliso-reservada.anotacion.json").read_text(encoding="utf-8"))["valores"]
    textos = {w["texto"] for w in lec2["paginas"][0]["palabras"]}
    print("Valores anotados que el OCR lee tal cual:",
          sum(1 for v in (reservada["numero"], reservada["cliente"], reservada["cliente_nif"]) if v in textos), "de 3")
    k = 150 / 72  # la foto se tomó a 150 ppp: puntos → píxeles
    fecha2 = next(w["texto"] for w in lec2["paginas"][0]["palabras"] if w["tipo_sugerido"] == "fecha")
    campos2 = [campo(lec2, "numero", reservada["numero"]), campo(lec2, "fecha", fecha2),
               campo(lec2, "cliente", reservada["cliente"], "persona"),
               campo(lec2, "cliente_nif", reservada["cliente_nif"]),
               {"nombre": "firma", "tipo": "eliminar", "pagina": 0, "bbox": [50 * k, 690 * k, 300 * k, 780 * k]},
               {"nombre": "sello", "tipo": "eliminar", "pagina": 0, "bbox": [215 * k, 695 * k, 315 * k, 740 * k]},
               {"nombre": "nota", "tipo": "eliminar", "pagina": 0, "bbox": [550 * k, 30 * k, 580 * k, 60 * k]}]
    c.post(f"/api/muestras/{mid2}/plantilla", json={"campos": campos2})
    t = time.time()
    z = c.get(f"/alta/muestras/{mid2}/generar", params={"cantidad": 5, "semilla": 7, "ocr": True})
    print(f"5 réplicas PNG en {time.time() - t:.1f} s (3 verificadas por OCR)")
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    inf = json.loads(zf.read("informe_verificacion.json"))
    print("Fallos por documento:", [d["fallos"] for d in inf["documentos"] if d["fallos"]] or "ninguno")
    print("EXIF en réplica:", dict(Image.open(io.BytesIO(zf.read("replica-00001.png"))).getexif()) or "ninguno")
    (salida / "replicas-png.zip").write_bytes(z.content)
    print(f"\nZIP guardados en {salida}")


if __name__ == "__main__":
    principal()
