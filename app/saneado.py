"""Saneado de fondos PDF e inspección independiente de testigos.

Saneado (PyMuPDF): borrados reales en las regiones marcadas, eliminación de todo lo
que no esté autorizado (metadatos, XMP, anotaciones, formularios, marcadores, enlaces,
JavaScript, miniaturas, adjuntos, texto oculto) y guardado en un archivo nuevo sin
actualizaciones incrementales.

Inspección (sin PyMuPDF): bytes del archivo, objetos decodificados con pypdf, texto con
pdfplumber (incluido el invisible) y renderización con pypdfium2 + OCR. Un testigo
detectado bloquea el lote. La ausencia de testigos conocidos no demuestra anonimato
universal: solo que los canales probados no conservan los valores conocidos.
"""
from __future__ import annotations

import io
import re
import unicodedata
from functools import lru_cache

import numpy as np
import pdfplumber
import pymupdf
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NullObject, StreamObject, TextStringObject

CLAVES_CATALOGO = ("OpenAction", "AA", "Names", "AcroForm", "Outlines", "Metadata", "PieceInfo",
                   "StructTreeRoot", "MarkInfo", "Threads", "Perms", "Legal", "Collection", "URI", "SpiderInfo")
CLAVES_PAGINA = ("AA", "Thumb", "PieceInfo", "Annots", "B", "StructParents", "Metadata")


# ------------------------------------------------------------------ saneado
def sanear(datos: bytes, paginas: list[int], borrados: dict[int, list[list[float]]]):
    """Devuelve un PDF nuevo con las ``paginas`` indicadas (en orden) y los ``borrados``
    aplicados (índices de página del original → rectángulos en puntos)."""
    doc = pymupdf.open("pdf", datos)
    nuevo = pymupdf.open()
    for i in paginas:
        nuevo.insert_pdf(doc, from_page=i, to_page=i, annots=False, links=False, widgets=False)
    doc.close()
    for destino, origen in enumerate(paginas):
        pagina = nuevo[destino]
        for annot in list(pagina.annots() or []):
            pagina.delete_annot(annot)
        for widget in list(pagina.widgets() or []):
            pagina.delete_widget(widget)
        for enlace in pagina.get_links():
            pagina.delete_link(enlace)
        for rect in borrados.get(origen, []):
            pagina.add_redact_annot(pymupdf.Rect(rect), fill=(1, 1, 1))
        # Borrado real: texto, píxeles de imágenes y trazos que tocan la región.
        pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        for clave in CLAVES_PAGINA:
            nuevo.xref_set_key(pagina.xref, clave, "null")
    nuevo.scrub(attached_files=True, clean_pages=True, embedded_files=True, hidden_text=True,
                javascript=True, metadata=True, redactions=True, redact_images=0, remove_links=True,
                reset_fields=True, reset_responses=True, thumbnails=True, xml_metadata=True)
    nuevo.set_toc([])
    catalogo = nuevo.pdf_catalog()
    for clave in CLAVES_CATALOGO:
        nuevo.xref_set_key(catalogo, clave, "null")
    nuevo.set_metadata({})
    nuevo.del_xml_metadata()
    salida = nuevo.tobytes(garbage=4, deflate=True, clean=True, no_new_id=True)
    nuevo.close()
    return salida


# ------------------------------------------------------------------ inventario independiente
def _texto(valor):
    return str(valor)


def presente(d, clave):
    """La clave existe y no es null (un saneado deja las claves eliminadas a null)."""
    v = d.get(clave)
    return v is not None and not isinstance(v.get_object() if hasattr(v, "get_object") else v, NullObject)


def inventario(datos: bytes):
    """Qué contiene el archivo fuera del contenido visible (lectura con pypdf)."""
    lector = PdfReader(io.BytesIO(datos))
    raiz = lector.trailer["/Root"]
    anot, campos, imagenes = [], [], 0
    for i, p in enumerate(lector.pages):
        for a in (p.get("/Annots") if presente(p, "/Annots") else None) or []:
            a = a.get_object()
            anot.append({"pagina": i, "subtipo": _texto(a.get("/Subtype")), "contenido": _texto(a.get("/Contents", ""))})
        try:
            imagenes += len(p.images)
        except Exception:  # noqa: BLE001 — una imagen ilegible no impide el inventario
            imagenes += 1
    for nombre, campo in (lector.get_fields() or {}).items():
        campos.append({"nombre": nombre, "valor": _texto(campo.get("/V", "")), "defecto": _texto(campo.get("/DV", ""))})
    nombres = raiz.get("/Names")
    nombres = nombres.get_object() if presente(raiz, "/Names") else {}
    return {
        "paginas": len(lector.pages),
        "revisiones": datos.count(b"%%EOF"),
        "metadatos": {k: _texto(v) for k, v in (lector.metadata or {}).items()},
        "xmp": presente(raiz, "/Metadata"),
        "anotaciones": anot,
        "formulario": campos,
        "marcadores": presente(raiz, "/Outlines") and bool(lector.outline),
        "javascript": "/JavaScript" in nombres or presente(raiz, "/OpenAction") or presente(raiz, "/AA"),
        "adjuntos": list(lector.attachments),
        "miniaturas": sum(1 for p in lector.pages if presente(p, "/Thumb")),
        "imagenes": imagenes,
    }


# ------------------------------------------------------------------ testigos
def _norm(texto):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", texto)).casefold()


def _codificaciones(testigo):
    return {testigo.encode("latin-1", "ignore"), testigo.encode("utf-8"), testigo.encode("utf-16-be"),
            testigo.encode("utf-8").hex().encode(), testigo.encode("utf-8").hex().upper().encode()}


def _recorrer(obj, visitados, cadenas, flujos):
    if isinstance(obj, IndirectObject):
        clave = (obj.idnum, obj.generation)
        if clave in visitados:
            return
        visitados.add(clave)
        try:
            obj = obj.get_object()
        except Exception:  # noqa: BLE001
            return
    if isinstance(obj, StreamObject):
        try:
            flujos.append(obj.get_data())
        except Exception:  # noqa: BLE001 — filtro no soportado: se usa el flujo crudo
            flujos.append(obj._data if hasattr(obj, "_data") else b"")
        for v in obj.values():
            _recorrer(v, visitados, cadenas, flujos)
    elif isinstance(obj, DictionaryObject):
        for v in obj.values():
            _recorrer(v, visitados, cadenas, flujos)
    elif isinstance(obj, ArrayObject):
        for v in obj:
            _recorrer(v, visitados, cadenas, flujos)
    elif isinstance(obj, (TextStringObject, str)):
        cadenas.append(str(obj))
    elif hasattr(obj, "original_bytes"):
        cadenas.append(obj.original_bytes.decode("latin-1"))


def objetos_decodificados(datos: bytes):
    """Todas las cadenas y flujos descomprimidos alcanzables, más los objetos huérfanos."""
    lector = PdfReader(io.BytesIO(datos), strict=False)
    visitados, cadenas, flujos = set(), [], []
    _recorrer(lector.trailer, visitados, cadenas, flujos)
    # Objetos no referenciados (revisiones anteriores, restos): recorrer la tabla xref.
    for gen, ids in getattr(lector, "xref", {}).items():
        for idnum in ids:
            _recorrer(IndirectObject(idnum, gen, lector), visitados, cadenas, flujos)
    return cadenas, flujos


@lru_cache(maxsize=1)
def motor_ocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return None
    return RapidOCR()


def ocr_imagen(imagen_rgb):
    """[(texto, polígono, confianza)] con RapidOCR (modelos PaddleOCR en ONNX)."""
    motor = motor_ocr()
    if motor is None:
        return None
    resultado, _ = motor(np.ascontiguousarray(imagen_rgb[:, :, ::-1]))
    return [(t, [[float(x), float(y)] for x, y in caja], float(c)) for caja, t, c in (resultado or [])]


def buscar_testigos(datos: bytes, testigos: list[str], ocr=False, dpi=150):
    """Busca cada testigo por varios canales. Devuelve [{testigo, canal, detalle}]."""
    hallazgos = []
    testigos = [t for t in dict.fromkeys(testigos) if t and len(t.strip()) >= 4]
    normalizados = {t: _norm(t) for t in testigos}
    for t in testigos:
        for cod in _codificaciones(t):
            if cod and cod in datos:
                hallazgos.append({"testigo": t, "canal": "bytes del archivo", "detalle": ""})
                break
    try:
        cadenas, flujos = objetos_decodificados(datos)
        texto_objetos = _norm(" ".join(cadenas))
        crudo = b"\n".join(flujos)
        for t, n in normalizados.items():
            if n in texto_objetos:
                hallazgos.append({"testigo": t, "canal": "objetos (cadenas)", "detalle": ""})
            elif any(c in crudo for c in _codificaciones(t) if c):
                hallazgos.append({"testigo": t, "canal": "objetos (flujos decodificados)", "detalle": ""})
    except Exception as exc:  # noqa: BLE001 — un PDF ilegible es en sí un hallazgo
        hallazgos.append({"testigo": "*", "canal": "objetos", "detalle": f"no legible con pypdf: {exc}"})
    # Cada revisión incremental anterior se abre como un PDF propio.
    finales = [m.end() for m in re.finditer(rb"%%EOF[\r\n]*", datos)]
    versiones = [(datos, "texto (incluido invisible)")]
    versiones += [(datos[:fin], f"revisión anterior {k + 1}") for k, fin in enumerate(finales[:-1])]
    for contenido, canal in versiones:
        try:
            with pdfplumber.open(io.BytesIO(contenido)) as pdf:
                for i, p in enumerate(pdf.pages):
                    texto = _norm("".join(c["text"] for c in p.chars) + " " + (p.extract_text() or ""))
                    compacto = texto.replace(" ", "")
                    for t, n in normalizados.items():
                        if n in texto or n.replace(" ", "") in compacto:
                            hallazgos.append({"testigo": t, "canal": canal, "detalle": f"página {i + 1}"})
        except Exception as exc:  # noqa: BLE001
            hallazgos.append({"testigo": "*", "canal": canal, "detalle": f"no legible: {exc}"})
    if ocr:
        from .verificar import renderizar
        lector = PdfReader(io.BytesIO(datos))
        for i in range(len(lector.pages)):
            lineas = ocr_imagen(renderizar(datos, i, dpi))
            if lineas is None:
                hallazgos.append({"testigo": "*", "canal": "render + OCR", "detalle": "OCR no instalado"})
                break
            texto = _norm(" ".join(l[0] for l in lineas))
            compacto = texto.replace(" ", "")
            for t, n in normalizados.items():
                if n.replace(" ", "") in compacto:
                    hallazgos.append({"testigo": t, "canal": "render + OCR", "detalle": f"página {i + 1}"})
    return hallazgos


def pixeles_en_blanco(datos: bytes, pagina: int, rects, dpi=100, tolerancia=8):
    """Comprueba que las regiones borradas no conservan tinta (verificación de píxeles)."""
    from .verificar import renderizar
    img = renderizar(datos, pagina, dpi).astype(np.int16)
    escala = dpi / 72
    fallos = []
    for r in rects:
        x0, y0, x1, y1 = (int(round(v * escala)) for v in r)
        zona = img[max(y0 + 1, 0):max(y1 - 1, 0), max(x0 + 1, 0):max(x1 - 1, 0)]
        if zona.size and (255 - zona.min()) > tolerancia:
            fallos.append({"rect": r, "tinta_max": int(255 - zona.min())})
    return fallos
