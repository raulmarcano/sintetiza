"""Controles independientes sobre el archivo que recibe el usuario.

El PDF se escribe con PyMuPDF y se comprueba con otras piezas: pdfplumber/pdfminer
para el texto, pypdf para la estructura y pypdfium2 + OpenCV para renderizar y
decodificar el QR. Un fallo de cualquiera de ellos se reporta como discrepancia.
"""
from __future__ import annotations

import io
import re

import cv2
import numpy as np
import pypdfium2
from pypdf import PdfReader

from . import extraccion, render_pdf

CAMPOS_FACTURA = ("numero", "emisor", "emisor_nif", "cliente", "cliente_nif", "cliente_direccion",
                  "fecha", "vencimiento", "base_centimos", "total_centimos")
COLUMNAS_LINEA = ("orden", "concepto", "cantidad", "precio_centimos", "descuento_pct", "iva_pct", "base_centimos")


def renderizar(datos: bytes, pagina=0, dpi=200):
    pdf = pypdfium2.PdfDocument(datos)
    try:
        imagen = pdf[pagina].render(scale=dpi / 72).to_numpy()
    finally:
        pdf.close()
    return np.ascontiguousarray(imagen[:, :, :3])


def decodificar_codigos(imagen):
    """Decodifica los QR visibles. Prueba dos detectores y varias escalas porque la
    detección de OpenCV depende de la resolución; devuelve los textos distintos."""
    gris = cv2.cvtColor(imagen, cv2.COLOR_RGB2GRAY) if imagen.ndim == 3 else imagen
    encontrados = []
    for detector in (cv2.QRCodeDetector(), cv2.QRCodeDetectorAruco()):
        for escala in (1.0, 0.75, 1.5, 0.5):
            img = gris if escala == 1.0 else cv2.resize(gris, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA)
            ok, textos, _, _ = detector.detectAndDecodeMulti(img)
            textos = [t for t in textos if t] if ok else []
            if not textos:
                texto = detector.detectAndDecode(img)[0]
                textos = [texto] if texto else []
            for t in textos:
                if t not in encontrados:
                    encontrados.append(t)
            if encontrados:
                return encontrados
    return encontrados


def estructura(datos: bytes):
    lector = PdfReader(io.BytesIO(datos))
    return {"paginas": len(lector.pages), "cifrado": lector.is_encrypted,
            "metadatos": {k: str(v) for k, v in (lector.metadata or {}).items()},
            "adjuntos": list(lector.attachments), "formulario": bool(lector.get_fields()),
            "anotaciones": sum(len(p.get("/Annots") or []) for p in lector.pages)}


def verificar_factura(datos: bytes, r, plantilla_extraccion):
    """Lee la réplica de vuelta y la contrasta con el registro. Devuelve discrepancias."""
    fallos = []
    est = estructura(datos)
    paginas = extraccion.leer_pdf(datos)
    if est["paginas"] != len(paginas):
        fallos.append(f"pypdf ve {est['paginas']} páginas y pdfplumber {len(paginas)}")
    if est["adjuntos"] or est["formulario"] or est["anotaciones"]:
        fallos.append(f"estructura no esperada: {est}")
    total = len(paginas)
    for i, p in enumerate(paginas, start=1):
        if f"Página {i} de {total}" not in extraccion.texto_pagina(p):
            fallos.append(f"paginación ausente o incorrecta en la página {i}")
    leido = extraccion.aplicar(plantilla_extraccion, paginas)
    for inc in leido["incidencias"]:
        fallos.append(f"lectura: {inc}")
    for campo in CAMPOS_FACTURA:
        if campo in plantilla_extraccion["campos"] and leido["valores"].get(campo) != r[campo]:
            fallos.append(f"{campo}: PDF={leido['valores'].get(campo)!r} registro={r[campo]!r}")
    lineas = leido["lineas"]
    if len(lineas) != len(r["lineas"]):
        fallos.append(f"líneas: PDF={len(lineas)} registro={len(r['lineas'])}")
    for a, b in zip(lineas, r["lineas"]):
        for c in COLUMNAS_LINEA:
            if a.get(c) != b[c]:
                fallos.append(f"línea {b['orden']}.{c}: PDF={a.get(c)!r} registro={b[c]!r}")
    # Aritmética sobre lo leído, sin usar el registro: detecta errores del generador.
    if sum(l.get("base_centimos", 0) for l in lineas) != leido["valores"].get("base_centimos"):
        fallos.append("la suma de las líneas leídas no coincide con la base leída")
    desglose = extraccion.desglose_texto(paginas[-1])
    if desglose != r["desglose_iva"]:
        fallos.append(f"desglose IVA: PDF={desglose} registro={r['desglose_iva']}")
    if leido["valores"].get("base_centimos", 0) + sum(d["cuota_centimos"] for d in desglose) != leido["valores"].get("total_centimos"):
        fallos.append("base + IVA leídos no suman el total leído")
    codigos = decodificar_codigos(renderizar(datos, 0))
    if codigos != [render_pdf.payload_qr(r)]:
        fallos.append(f"QR: leído={codigos} esperado={render_pdf.payload_qr(r)!r}")
    return fallos


# ------------------------------------------------------------------ contratos
def verificar_contrato(datos: bytes, r):
    fallos = []
    est = estructura(datos)
    paginas = extraccion.leer_pdf(datos)
    total = len(paginas)
    if est["paginas"] != total:
        fallos.append("pypdf y pdfplumber no coinciden en el número de páginas")
    texto = re.sub(r"\s+", " ", " ".join(extraccion.texto_pagina(p) for p in paginas))
    for i, p in enumerate(paginas, start=1):
        t = extraccion.texto_pagina(p)
        if r["referencia"] not in t:
            fallos.append(f"la cabecera de la página {i} no contiene la referencia")
        if f"Página {i} de {total}" not in t:
            fallos.append(f"paginación incorrecta en la página {i}")
    esperados = {
        "arrendador": r["arrendador"], "arrendatario": r["arrendatario"],
        "arrendador_dni": r["arrendador_dni"], "arrendatario_dni": r["arrendatario_dni"],
        "renta_mensual": render_pdf.contabilidad.euros(r["renta_mensual_centimos"]).replace("\xa0", " "),
        "renta_mensual_letras": r["renta_mensual_letras"], "renta_anual_letras": r["renta_anual_letras"],
        "inicio": r["inicio_largo"], "fin": r["fin_largo"], "firma": r["firma_larga"],
    }
    for nombre, valor in esperados.items():
        if valor not in texto:
            fallos.append(f"{nombre}: {valor!r} no aparece")
    # Las identidades se repiten coherentes en cabecera, cláusulas y anexo.
    for parte in ("arrendador", "arrendatario"):
        if texto.count(r[parte]) < 3:
            fallos.append(f"{parte} aparece {texto.count(r[parte])} veces (se esperan ≥ 3)")
        articulo = {"H": "el", "M": "la"}[r[f"{parte}_genero"]]
        sufijo = {"H": "arrendador" if parte == "arrendador" else "arrendatario",
                  "M": "arrendadora" if parte == "arrendador" else "arrendataria"}[r[f"{parte}_genero"]]
        if f"{articulo} {sufijo}".lower() not in texto.lower():
            fallos.append(f"concordancia de género ausente para {parte}")
    return fallos
