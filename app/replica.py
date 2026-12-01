"""Réplica de documentos de ejemplo (PDF o imagen) con datos sintéticos.

Flujo de la prueba de concepto:

1. ``leer_muestra``: pdfplumber para PDF digital; RapidOCR (modelos PaddleOCR en ONNX,
   CPU) para imágenes y páginas escaneadas. OpenCV localiza y decodifica los QR. Se
   guardan cajas, texto, confianza y el sistema de coordenadas (pt en PDF, px en imagen).
2. El operador marca en el frontal qué cajas son campos (el tipo se propone solo) y
   dibuja las regiones que hay que eliminar (firmas, sellos). Las demás apariciones del
   mismo valor se enlazan solas y los QR detectados se sustituyen por uno de prueba.
   Un campo puede ser una fórmula sobre otros (regla de negocio): ``base * 21 / 100``.
3. ``esquema``: los campos marcados se convierten en una plantilla del motor; los rangos
   se derivan del valor original (importes en torno al original, fechas ±1 año).
4. ``generar``: fondo saneado (borrado real + limpieza de metadatos en PDF; *inpainting*
   de OpenCV en imagen) sobre el que se escriben los valores sintéticos.
5. Verificación de cada réplica: lectura de vuelta, decodificación del QR y búsqueda de
   los valores originales (testigos) en el archivo de salida.
"""
from __future__ import annotations

import ast
import csv
import difflib
import io
import json
import operator
import re
import uuid
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

from . import contabilidad, extraccion, formato_original, motor, render_pdf, saneado, verificar
from .esquema import Plantilla
from .trabajos import directorio_datos

EXT_IMAGEN = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
TIPOS = ("texto", "persona", "direccion", "empresa", "importe", "fecha", "nif", "entero", "codigo", "texto_fijo",
         "formula", "eliminar", "qr")
SIN_DATO = {"texto_fijo", "eliminar", "qr"}  # no generan columna en el registro
DPI_OCR = 150


def carpeta(muestra_id):
    if not re.fullmatch(r"[0-9a-f]{12}", muestra_id):
        raise KeyError(muestra_id)
    return directorio_datos() / "muestras" / muestra_id


def es_dato(campo):
    return campo["tipo"] not in SIN_DATO


# ------------------------------------------------------------------ 1. ingesta
def _ocr_palabras(imagen_rgb, escala=1.0):
    lineas = saneado.ocr_imagen(imagen_rgb)
    if lineas is None:
        raise RuntimeError("OCR no disponible: instala rapidocr_onnxruntime")
    palabras = []
    for texto, poligono, confianza in lineas:
        xs, ys = [p[0] / escala for p in poligono], [p[1] / escala for p in poligono]
        palabras.append({"texto": texto, "x0": round(min(xs), 2), "x1": round(max(xs), 2), "top": round(min(ys), 2),
                         "bottom": round(max(ys), 2), "tam": round((max(ys) - min(ys)) * 0.8, 2),
                         "confianza": round(confianza, 3)})
    return palabras


def _codigos(imagen_rgb, escala=1.0):
    """QR localizados y decodificados con OpenCV (bbox en unidades de la página)."""
    salida = []
    for detector in (cv2.QRCodeDetector(), cv2.QRCodeDetectorAruco()):
        ok, textos, puntos, _ = detector.detectAndDecodeMulti(cv2.cvtColor(imagen_rgb, cv2.COLOR_RGB2GRAY))
        if ok and puntos is not None:
            for texto, pts in zip(textos, puntos):
                xs, ys = pts[:, 0] / escala, pts[:, 1] / escala
                salida.append({"texto": texto, "bbox": [round(float(xs.min()), 1), round(float(ys.min()), 1),
                                                       round(float(xs.max()), 1), round(float(ys.max()), 1)]})
            if salida:
                break
    return salida


def leer_muestra(datos: bytes, nombre: str):
    """Guarda la muestra y su lectura. Devuelve el identificador."""
    ext = Path(nombre).suffix.lower()
    if ext != ".pdf" and ext not in EXT_IMAGEN:
        raise ValueError("Sube un PDF o una imagen (PNG, JPG, TIFF…)")
    muestra_id = uuid.uuid4().hex[:12]
    destino = carpeta(muestra_id)
    destino.mkdir(parents=True)
    if ext == ".pdf":
        (destino / "original.pdf").write_bytes(datos)
        paginas = extraccion.leer_pdf(datos)
        for p in paginas:
            imagen = verificar.renderizar(datos, p["indice"], DPI_OCR)
            p["origen"] = "texto digital"
            if not p["tiene_texto"]:  # página escaneada: OCR sobre el render
                p["palabras"] = _ocr_palabras(imagen, DPI_OCR / 72)
                p["origen"] = "OCR"
            p["codigos"] = _codigos(imagen, DPI_OCR / 72)
        lectura = {"tipo": "pdf", "unidad": "pt", "paginas": paginas}
    else:
        img = Image.open(io.BytesIO(datos))
        exif = bool(img.getexif())
        rgb = np.array(img.convert("RGB"))
        Image.fromarray(rgb).save(destino / "original.png")  # copia de trabajo sin EXIF/GPS
        lectura = {"tipo": "imagen", "unidad": "px", "exif_en_original": exif, "paginas": [{
            "indice": 0, "ancho": rgb.shape[1], "alto": rgb.shape[0], "rotacion": 0, "origen": "OCR",
            "sistema": "px, origen arriba-izquierda", "palabras": _ocr_palabras(rgb), "codigos": _codigos(rgb)}]}
    for p in lectura["paginas"]:
        for w in p["palabras"]:
            w["tipo_sugerido"] = tipo_texto_campo(w["texto"])
    lectura.update({"id": muestra_id, "nombre": nombre})
    (destino / "lectura.json").write_text(json.dumps(lectura, ensure_ascii=False), encoding="utf-8")
    return muestra_id


def tipo_texto_campo(texto):
    from .inferencia import tipo_texto
    tipo, _ = tipo_texto(texto)
    return tipo  # «texto»: se sustituye conservando la forma; «texto_fijo» lo conserva


def lectura(muestra_id):
    datos = json.loads((carpeta(muestra_id) / "lectura.json").read_text(encoding="utf-8"))
    for p in datos["paginas"]:  # el tipo sugerido se recalcula con las reglas vigentes
        for w in p["palabras"]:
            w["tipo_sugerido"] = tipo_texto_campo(w["texto"])
    return datos


def listar():
    raiz = directorio_datos() / "muestras"
    if not raiz.exists():
        return []
    salida = []
    for d in sorted(raiz.iterdir(), key=lambda d: d.stat().st_mtime, reverse=True):
        if (d / "lectura.json").exists():
            lec = json.loads((d / "lectura.json").read_text(encoding="utf-8"))
            plantilla = cargar_plantilla(d.name)
            salida.append({"id": d.name, "nombre": lec["nombre"], "tipo": lec["tipo"], "paginas": len(lec["paginas"]),
                           "campos": len(plantilla["campos"]) if plantilla else 0,
                           "version": plantilla["version"] if plantilla else 0})
    return salida


def imagen_pagina(muestra_id, pagina=0, dpi=108):
    d = carpeta(muestra_id)
    if (d / "original.png").exists():
        return (d / "original.png").read_bytes()
    buf = io.BytesIO()
    Image.fromarray(verificar.renderizar((d / "original.pdf").read_bytes(), pagina, dpi)).save(buf, format="PNG")
    return buf.getvalue()


# ------------------------------------------------------------------ 2. plantilla de documento
def guardar_plantilla(muestra_id, campos, nombre=None, enlazar=True):
    """Guarda una versión nueva; las anteriores se conservan (plantilla.vN.json)."""
    d = carpeta(muestra_id)
    anterior = cargar_plantilla(muestra_id)
    version = (anterior["version"] + 1) if anterior else 1
    limpios = []
    for c in campos:
        if c.get("origen"):
            continue  # los enlaces automáticos se recalculan en cada guardado
        clave = re.sub(r"[^a-z0-9_]", "_", c["nombre"].strip().lower())
        if not re.fullmatch(r"[a-z][a-z0-9_]*", clave):
            raise ValueError(f"Nombre de campo no válido: {c['nombre']!r}")
        if c["tipo"] not in TIPOS:
            raise ValueError(f"Tipo no válido: {c['tipo']}")
        limpios.append({"nombre": clave, "tipo": c["tipo"], "pagina": int(c.get("pagina", 0)),
                        "bbox": [round(float(v), 2) for v in c["bbox"]], "original": c.get("original", ""),
                        "formula": c.get("formula", ""), "tam": float(c.get("tam") or 0)})
    if enlazar:
        lec = lectura(muestra_id)
        limpios += enlazar_repeticiones(limpios, [p["palabras"] for p in lec["paginas"]])
        limpios += _qr_detectados(limpios, lec)
    if len({c["nombre"] for c in limpios}) != len(limpios):
        raise ValueError("Hay nombres de campo repetidos")
    plantilla = {"muestra": muestra_id, "nombre": nombre or lectura(muestra_id)["nombre"], "version": version,
                 "guardado": datetime.now().isoformat(timespec="seconds"), "campos": limpios}
    esquema(plantilla)  # valida antes de guardar
    texto = json.dumps(plantilla, ensure_ascii=False, indent=2)
    (d / f"plantilla.v{version}.json").write_text(texto, encoding="utf-8")
    (d / "plantilla.json").write_text(texto, encoding="utf-8")
    return plantilla


def _solapan(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _normal(texto):
    return texto.replace("€", "").replace(" ", "").strip()


def enlazar_repeticiones(campos, palabras_por_pagina):
    """Las demás apariciones del texto original de un campo se enlazan como «= campo»."""
    nuevos = []
    for c in list(campos):
        if not es_dato(c) or c["tipo"] == "formula" or len(_normal(c["original"])) < 3:
            continue
        k = 2
        for n, palabras in enumerate(palabras_por_pagina):
            for w in palabras:
                caja = [w["x0"], w["top"], w["x1"], w["bottom"]]
                if _normal(w["texto"]) != _normal(c["original"]):
                    continue
                if any(x["pagina"] == n and _solapan(caja, x["bbox"]) for x in campos + nuevos):
                    continue
                nuevos.append({"nombre": f"{c['nombre']}_{k}", "tipo": "formula", "pagina": n, "bbox": caja,
                               "original": w["texto"], "formula": c["nombre"], "tam": w.get("tam", c["tam"]),
                               "origen": c["nombre"]})
                k += 1
    return nuevos


def _qr_detectados(campos, lec):
    """Cada QR detectado se sustituye por uno de prueba con los datos sintéticos."""
    nuevos = []
    for n, p in enumerate(lec["paginas"]):
        for k, codigo in enumerate(p.get("codigos", []), start=1):
            if any(x["pagina"] == n and _solapan(codigo["bbox"], x["bbox"]) for x in campos):
                continue
            nuevos.append({"nombre": f"qr_p{n + 1}_{k}", "tipo": "qr", "pagina": n, "bbox": codigo["bbox"],
                           "original": codigo["texto"], "formula": "", "tam": 0, "origen": "codigo detectado"})
    return nuevos


def cargar_plantilla(muestra_id):
    ruta = carpeta(muestra_id) / "plantilla.json"
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None


def _leer_importe(texto):
    partes = formato_original.partes_importe(texto)
    return partes["centimos"] if partes else 1000


def _leer_fecha(texto):
    partes = formato_original.partes_fecha(texto)
    return partes["valor"] if partes else date(2025, 1, 1)


def esquema(plantilla):
    """Convierte los campos marcados en una plantilla del motor (tipos y rangos)."""
    campos = {}
    for c in plantilla["campos"]:
        t, o = c["tipo"], c["original"]
        base = {"etiqueta": c["nombre"]}
        if t in ("persona", "direccion", "empresa"):
            campos[c["nombre"]] = {**base, "tipo": t}
        elif t == "importe":
            v = max(abs(_leer_importe(o)), 100)
            campos[c["nombre"]] = {**base, "tipo": "entero", "min": max(1, v // 4), "max": v * 4, "moneda": True,
                                   "distribucion": {"tipo": "lognormal", "mediana": v, "sigma": 0.5}}
        elif t == "fecha":
            f = _leer_fecha(o)
            campos[c["nombre"]] = {**base, "tipo": "fecha", "desde": f - timedelta(days=365), "hasta": f + timedelta(days=365)}
        elif t == "nif":
            clase = "cif" if o[:1].isalpha() and o[:1].upper() not in "XYZ" else "dni"
            campos[c["nombre"]] = {**base, "tipo": "nif", "clase": clase}
        elif t == "entero":
            v = int(re.sub(r"\D", "", o) or 1)
            campos[c["nombre"]] = {**base, "tipo": "entero", "min": max(0, v // 2), "max": v * 2 + 1}
        elif t == "codigo":
            m = re.match(r"^(.*?)(\d+)$", o)
            prefijo, ancho = (m.group(1), len(m.group(2))) if m else ("DOC-", 6)
            campos[c["nombre"]] = {**base, "tipo": "secuencia", "prefijo": prefijo, "ancho": ancho}
        elif t == "formula":
            _validar_formula(c["formula"], set(campos))
            campos[c["nombre"]] = {**base, "tipo": "constante", "valor": 0}
        elif t == "texto":
            campos[c["nombre"]] = {**base, "tipo": "constante", "valor": o}  # se rellena en registros()
    if not campos:
        raise ValueError("Ningún campo genera datos: todos son «texto_fijo» (se conservan), «eliminar» o «qr». "
                         "Cambia el tipo de al menos uno, p. ej. a «texto», «empresa» o «importe».")
    return Plantilla(clave=f"doc_{plantilla['muestra']}", nombre=plantilla["nombre"], unidad="documento",
                     version=plantilla["version"], campos=campos)


# ------------------------------------------------------------------ reglas de negocio (fórmulas)
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _validar_formula(formula, disponibles):
    try:
        arbol = ast.parse(formula, mode="eval")
    except SyntaxError:
        raise ValueError(f"Fórmula no válida: {formula!r}") from None
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Name) and nodo.id not in disponibles:
            raise ValueError(f"La fórmula usa {nodo.id}, que no es un campo anterior")
        if not isinstance(nodo, (ast.Expression, ast.BinOp, ast.Name, ast.Constant, ast.Load, *_OPS)):
            raise ValueError("Las fórmulas solo admiten campos, números y + − × ÷")
    return arbol


def _evaluar(nodo, fila):
    if isinstance(nodo, ast.Expression):
        return _evaluar(nodo.body, fila)
    if isinstance(nodo, ast.Constant):
        return nodo.value
    if isinstance(nodo, ast.Name):
        return fila[nodo.id]
    return _OPS[type(nodo.op)](_evaluar(nodo.left, fila), _evaluar(nodo.right, fila))


def registros(plantilla, cantidad, semilla):
    esq = esquema(plantilla)
    formulas = {c["nombre"]: ast.parse(c["formula"], mode="eval") for c in plantilla["campos"] if c["tipo"] == "formula"}
    textos = [c for c in plantilla["campos"] if c["tipo"] == "texto"]
    for i, fila in enumerate(motor.filas(esq, cantidad, semilla)):
        for c in textos:
            rng = np.random.default_rng(np.random.SeedSequence(semilla, spawn_key=(i, motor.clave_campo(esq, c["nombre"]))))
            fila[c["nombre"]] = formato_original.con_patron(c["original"], rng)
        for nombre, arbol in formulas.items():
            valor = _evaluar(arbol, fila)
            # «= campo» repite el valor (texto o importe); el resto se redondea al céntimo.
            fila[nombre] = valor if isinstance(valor, str) else contabilidad.redondear_centimos(int(round(valor * 1000)), 1000)
        yield fila


# ------------------------------------------------------------------ 3. representación
def _mapa(plantilla):
    return {c["nombre"]: c for c in plantilla["campos"]}


def formatear(campo, valor, campos=None):
    """Texto que se escribe en el documento, con el formato del valor original."""
    if campo["tipo"] == "formula" and campos and campo.get("formula") in campos:
        origen = campos[campo["formula"]]
        return formatear({**origen, "original": campo["original"] or origen["original"]}, valor, campos)
    t, o = campo["tipo"], campo["original"]
    if t in ("importe", "formula") and not isinstance(valor, str):
        partes = formato_original.partes_importe(o) or {"pre": "", "suf": " €", "decimal": ",", "miles": "."}
        return formato_original.escribir_importe(valor, partes)
    if t == "fecha":
        return formato_original.escribir_fecha(valor, o)
    return str(valor)


def payload_qr(plantilla, fila):
    datos = "|".join(f"{c['nombre']}={formatear(c, fila[c['nombre']], _mapa(plantilla))}"
                     for c in plantilla["campos"] if es_dato(c) and c["tipo"] != "formula")
    return f"PRUEBA-SINTETICA|{datos}"


def _alinear(campo):
    return 2 if campo["tipo"] in ("importe", "formula", "entero") else 0


def _borrados(plantilla):
    salida = {}
    for c in plantilla["campos"]:
        if c["tipo"] != "texto_fijo":
            x0, y0, x1, y1 = c["bbox"]
            salida.setdefault(c["pagina"], []).append([x0 - 1, y0 - 1, x1 + 1, y1 + 1])
    return salida


def _fondo_pdf(plantilla, datos):
    paginas = list(range(len(lectura(plantilla["muestra"])["paginas"])))
    return saneado.sanear(datos, paginas, _borrados(plantilla))


def _fondo_imagen(plantilla, rgb):
    mascara = np.zeros(rgb.shape[:2], np.uint8)
    for rects in _borrados(plantilla).values():
        for x0, y0, x1, y1 in rects:
            # Las cajas del OCR son más altas que el texto y se solapan con la línea vecina:
            # la máscara se recorta un 12 % por arriba y por abajo para no borrarla.
            recorte = 0.12 * (y1 - y0)
            cv2.rectangle(mascara, (int(x0) - 2, int(y0 + recorte)), (int(x1) + 2, int(y1 - recorte)), 255, -1)
    # Reconstrucción del papel dentro de la máscara (técnica clásica; LaMa sería el candidato si no basta).
    return cv2.inpaint(rgb, mascara, 5, cv2.INPAINT_TELEA)


def _color_texto(rgb, bbox):
    x0, y0, x1, y1 = (int(round(v)) for v in bbox)
    zona = rgb[max(y0, 0):y1, max(x0, 0):x1].reshape(-1, 3)
    if not len(zona):
        return (20, 20, 20)
    suma = zona.sum(axis=1)
    return tuple(int(v) for v in zona[suma <= np.percentile(suma, 10)].mean(axis=0))


FUENTES_IMAGEN = {
    "proporcional": ("C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    "monoespaciada": ("C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/cour.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
}


def _fuente(px, estilo="proporcional"):
    for ruta in FUENTES_IMAGEN[estilo]:
        if Path(ruta).exists():
            return ImageFont.truetype(ruta, px)
    return ImageFont.load_default(size=px)


def _estilo_y_tamano(dibujo, campo):
    """Fuente que mejor reproduce el ancho del texto original en su caja (p. ej. térmica)."""
    x0, y0, x1, y1 = campo["bbox"]
    alto = max(8, int((y1 - y0) * 0.9))
    if not campo["original"]:
        return "proporcional", alto
    mejor = None
    for estilo in FUENTES_IMAGEN:
        for escala in (1.0, 0.9, 0.8, 0.7):
            px = max(8, int(alto * escala))
            error = abs(dibujo.textlength(campo["original"], font=_fuente(px, estilo)) - (x1 - x0)) / (x1 - x0)
            if mejor is None or error < mejor[0]:
                mejor = (error, estilo, px)
    return mejor[1], mejor[2]


def _qr_imagen(texto, lado):
    """QR con un número entero de píxeles por módulo y zona de silencio, centrado en ``lado``."""
    qr = render_pdf.qrcode.QRCode(border=4, error_correction=render_pdf.qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(texto)
    qr.make(fit=True)
    modulos = qr.modules_count + 8
    qr.box_size = max(1, lado // modulos)
    img = qr.make_image().convert("RGB")
    lienzo = Image.new("RGB", (lado, lado), "white")
    lienzo.paste(img, ((lado - img.width) // 2, (lado - img.height) // 2))
    return lienzo


def generar(muestra_id, cantidad, semilla, verificar_ocr=False):
    """Devuelve (zip bytes, informe). El ZIP contiene réplicas, CSV, JSON, manifiesto e informe."""
    plantilla = cargar_plantilla(muestra_id)
    if not plantilla or not plantilla["campos"]:
        raise ValueError("Marca al menos un campo antes de generar")
    lec = lectura(muestra_id)
    d = carpeta(muestra_id)
    filas = list(registros(plantilla, cantidad, semilla))
    originales = [c["original"] for c in plantilla["campos"] if c["tipo"] != "texto_fijo" and c["original"]]
    informe = {"muestra": muestra_id, "version_plantilla": plantilla["version"], "cantidad": cantidad,
               "semilla": semilla, "documentos": [], "testigos_buscados": originales}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if lec["tipo"] == "pdf":
            fondo_bytes = _fondo_pdf(plantilla, (d / "original.pdf").read_bytes())
            informe["fondo"] = {"inventario": saneado.inventario(fondo_bytes),
                                "testigos": saneado.buscar_testigos(fondo_bytes, originales)}
            for i, fila in enumerate(filas, start=1):
                contenido = _replica_pdf(plantilla, fondo_bytes, fila)
                nombre = f"replica-{i:05d}.pdf"
                z.writestr(nombre, contenido)
                informe["documentos"].append({"archivo": nombre, **_verificar_pdf(plantilla, contenido, fila, originales)})
        else:
            rgb = np.array(Image.open(d / "original.png").convert("RGB"))
            fondo = _fondo_imagen(plantilla, rgb)
            for i, fila in enumerate(filas, start=1):
                img = _replica_imagen(plantilla, rgb, fondo, fila)
                salida = io.BytesIO()
                img.save(salida, format="PNG")  # imagen nueva: sin EXIF/GPS ni miniaturas del original
                nombre = f"replica-{i:05d}.png"
                z.writestr(nombre, salida.getvalue())
                doc = {"archivo": nombre, "fallos": _verificar_qr(plantilla, np.array(img), fila)}
                if verificar_ocr and i <= 3:
                    doc["fallos"] += _verificar_imagen(plantilla, np.array(img), fila, originales)
                    doc["ocr"] = True
                informe["documentos"].append(doc)
        texto_csv = io.StringIO()
        escritor = csv.DictWriter(texto_csv, fieldnames=list(filas[0]))
        escritor.writeheader()
        escritor.writerows(filas)
        z.writestr("registros.csv", texto_csv.getvalue())
        z.writestr("registros.json", json.dumps(filas, ensure_ascii=False, default=str, indent=1))
        informe["resumen"] = {"documentos": len(filas),
                              "con_fallos": sum(1 for x in informe["documentos"] if x["fallos"]),
                              "testigos_en_fondo": len(informe.get("fondo", {}).get("testigos", []))}
        manifiesto = motor.manifiesto(esquema(plantilla), cantidad, semilla, plantilla_documento=plantilla)
        z.writestr("manifiesto.json", json.dumps(manifiesto, ensure_ascii=False, indent=2, default=str))
        z.writestr("informe_verificacion.json", json.dumps(informe, ensure_ascii=False, indent=2, default=str))
    return buf.getvalue(), informe


def _replica_pdf(plantilla, fondo_bytes, fila):
    doc = pymupdf.open("pdf", fondo_bytes)
    campos = _mapa(plantilla)
    for c in plantilla["campos"]:
        pagina = doc[c["pagina"]]
        if c["tipo"] == "qr":
            pagina.insert_image(pymupdf.Rect(c["bbox"]), stream=render_pdf.qr_png(payload_qr(plantilla, fila)))
        if not es_dato(c):
            continue
        x0, y0, x1, y1 = c["bbox"]
        tam = c["tam"] or (y1 - y0) * 0.85
        # La caja original se ensancha hacia el lado libre para valores más largos.
        rect = (x0, y0 - 1, x1 + 120, y1 + 1) if _alinear(c) == 0 else (x0 - 80, y0 - 1, x1, y1 + 1)
        render_pdf.Lienzo(pagina, c["pagina"] + 1).texto(rect, formatear(c, fila[c["nombre"]], campos), tam,
                                                         _alinear(c), campo=c["nombre"])
    return render_pdf._guardar(doc, f"réplica {plantilla['nombre']}")


def _replica_imagen(plantilla, rgb, fondo, fila):
    img = Image.fromarray(fondo.copy())
    dibujo = ImageDraw.Draw(img)
    campos = _mapa(plantilla)
    for c in plantilla["campos"]:
        x0, y0, x1, y1 = c["bbox"]
        if c["tipo"] == "qr":
            # La caja detectada no incluye la zona de silencio: se amplía un 15 % por lado.
            margen = 0.15 * (x1 - x0)
            lado = int(max(x1 - x0, y1 - y0) + 2 * margen)
            img.paste(_qr_imagen(payload_qr(plantilla, fila), lado), (int(x0 - margen), int(y0 - margen)))
        if not es_dato(c):
            continue
        texto = formatear(c, fila[c["nombre"]], campos)
        estilo, px = _estilo_y_tamano(dibujo, c)
        fuente = _fuente(px, estilo)
        x = x1 - dibujo.textlength(texto, font=fuente) if _alinear(c) == 2 else x0
        dibujo.text((x, y0 + (y1 - y0) / 2), texto, font=fuente, fill=_color_texto(rgb, c["bbox"]), anchor="lm")
    return img


# ------------------------------------------------------------------ 4. verificación
def _verificar_qr(plantilla, rgb, fila):
    esperados = [payload_qr(plantilla, fila)] if any(c["tipo"] == "qr" for c in plantilla["campos"]) else []
    leidos = verificar.decodificar_codigos(rgb)
    return [] if sorted(leidos) == sorted(esperados) else [f"QR: leídos {leidos}, esperados {esperados}"]


def _verificar_pdf(plantilla, contenido, fila, originales):
    paginas = extraccion.leer_pdf(contenido)
    campos = _mapa(plantilla)
    fallos = []
    for c in plantilla["campos"]:
        if not es_dato(c):
            continue
        x0, y0, x1, y1 = c["bbox"]
        dentro, _ = extraccion.palabras_en(paginas[c["pagina"]]["palabras"], [x0 - 82, y0 - 3, x1 + 122, y1 + 3])
        leido, esperado = extraccion.unir(dentro), formatear(c, fila[c["nombre"]], campos)
        if esperado not in leido:
            fallos.append(f"{c['nombre']}: leído {leido!r}, esperado {esperado!r}")
    nuevos = {formatear(c, fila[c["nombre"]], campos) for c in plantilla["campos"] if es_dato(c)}
    for h in saneado.buscar_testigos(contenido, [o for o in originales if o not in nuevos]):
        fallos.append(f"valor original {h['testigo']!r} presente en {h['canal']}")
    for n in range(len(paginas)):
        fallos += _verificar_qr({**plantilla, "campos": [c for c in plantilla["campos"] if c["pagina"] == n]},
                                verificar.renderizar(contenido, n, 200), fila)
    return {"fallos": fallos}


def _parecido(a, b):
    a, b = a.casefold().replace(" ", ""), b.casefold().replace(" ", "")
    if a and a in b:  # el OCR suele unir etiqueta y valor en una caja («TransactionID:#c1f9…»)
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _verificar_imagen(plantilla, rgb, fila, originales, umbral=0.85):
    """Lectura OCR de vuelta, tolerante a errores típicos del OCR (tildes, ñ)."""
    palabras = _ocr_palabras(rgb)
    campos = _mapa(plantilla)
    fallos = []
    for c in plantilla["campos"]:
        if not es_dato(c):
            continue
        esperado = formatear(c, fila[c["nombre"]], campos)
        cercanas = [w["texto"] for w in palabras if _solapan([w["x0"], w["top"], w["x1"], w["bottom"]],
                                                            [c["bbox"][0] - 5, c["bbox"][1] - 5, c["bbox"][2] + 200, c["bbox"][3] + 5])]
        mejor = max((_parecido(esperado, t) for t in cercanas), default=0)
        if mejor < umbral:
            fallos.append(f"{c['nombre']}: OCR lee {cercanas}, esperado {esperado!r} (parecido {mejor:.2f})")
    texto = " ".join(w["texto"] for w in palabras).replace(" ", "")
    fallos += [f"valor original {o!r} visible" for o in originales if len(o) > 3 and o.replace(" ", "") in texto]
    return fallos
