"""Renderizado PDF con PyMuPDF.

Una *plantilla de presentación* (dict JSON) decide dónde y cómo se muestra cada dato,
incluida la continuación de página. Sirve para las dos estrategias:

* ``remaquetacion``: el maquetador dibuja también los elementos fijos del diseño.
* ``fondo``: se parte de un fondo saneado y aprobado (primera página y continuación) y
  solo se recompone el área variable: campos, líneas, totales, paginación y QR.

Coordenadas en puntos PDF, origen arriba a la izquierda (igual que pdfplumber).
Licencia: PyMuPDF es AGPL o comercial. Revisar el encaje antes de distribuir.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import pymupdf
import qrcode

from . import contabilidad

# Helvetica integrada en PyMuPDF (Nimbus Sans): portable entre equipos y con ToUnicode
# correcto. Arial de Windows mapea «-» a U+00AD y rompe la lectura de vuelta.
FUENTES = {"normal": "helv", "negrita": "hebo"}
GRIS = (0.42, 0.45, 0.47)
ACENTO = (0.0, 0.0, 0.561)  # #00008F, identidad AXActitud
MARCA_PRUEBA = "DOCUMENTO SINTÉTICO DE PRUEBA · SIN VALIDEZ FISCAL"


_FUENTES = {}


def fuente(estilo="normal"):
    if estilo not in _FUENTES:
        _FUENTES[estilo] = pymupdf.Font(FUENTES[estilo])
    return _FUENTES[estilo]


def fuentes_manifiesto():
    return {estilo: {"pymupdf": nombre, "nombre": fuente(estilo).name, "version_pymupdf": pymupdf.VersionBind}
            for estilo, nombre in FUENTES.items()}


def qr_png(texto):
    img = qrcode.make(texto, box_size=6, border=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def payload_qr(r):
    """Código identificable de prueba con datos sintéticos (no es VERI*FACTU ni TicketBAI)."""
    total = contabilidad.euros(r["total_centimos"]).replace("\xa0€", "").replace(".", "").replace(",", ".")
    return (f"PRUEBA-SINTETICA|v1|num={r['numero']}|nif={r['emisor_nif']}|fecha={r['fecha']}"
            f"|total={total}|{r.get('moneda', 'EUR')}")


@dataclass
class Incidencia:
    pagina: int
    campo: str
    tipo: str
    detalle: str


@dataclass
class Lienzo:
    """Escritura de texto con medida de anchura real y registro de desbordamientos."""
    pagina: pymupdf.Page
    numero: int
    incidencias: list = field(default_factory=list)

    def texto(self, rect, s, tam=10, alinear=0, negrita=False, color=(0, 0, 0), campo="", minimo=0.75):
        rect = pymupdf.Rect(rect)
        f = fuente("negrita" if negrita else "normal")
        t = tam
        ancho = f.text_length(s, t)
        while ancho > rect.width and t > tam * minimo:
            t = round(t - 0.25, 2)
            ancho = f.text_length(s, t)
        if ancho > rect.width + 0.01:
            self.incidencias.append(Incidencia(self.numero, campo, "desborda",
                                               f"{ancho:.1f} pt en {rect.width:.1f} pt: {s!r}"))
        elif t < tam:
            self.incidencias.append(Incidencia(self.numero, campo, "reducido", f"{tam} → {t} pt"))
        if alinear == 2:
            x = rect.x1 - ancho
        elif alinear == 1:
            x = rect.x0 + (rect.width - ancho) / 2
        else:
            x = rect.x0
        y = rect.y0 + (rect.height + t * 0.72) / 2
        tw = pymupdf.TextWriter(self.pagina.rect, color=color)
        tw.append((x, y), s, font=f, fontsize=t)
        tw.write_text(self.pagina)
        return t

    def linea(self, x0, y0, x1, y1, color=GRIS, ancho=0.6):
        self.pagina.draw_line((x0, y0), (x1, y1), color=color, width=ancho)


# ------------------------------------------------------------------ factura: diseño por defecto
def _r(*v):
    return list(v)


PRESENTACION_FACTURA = {
    "id": "factura-remaquetacion",
    "version": 1,
    "pagina": [595.28, 841.89],
    "estaticos": [
        {"texto": "FACTURA", "rect": _r(40, 36, 300, 66), "tam": 22, "negrita": True, "color": ACENTO, "paginas": "primera"},
        {"texto": "NIF emisor:", "rect": _r(40, 98, 105, 110), "tam": 9, "color": GRIS, "paginas": "primera"},
        {"texto": "Facturar a", "rect": _r(40, 128, 200, 140), "tam": 9, "negrita": True, "color": GRIS, "paginas": "primera"},
        {"texto": "NIF cliente:", "rect": _r(40, 160, 105, 172), "tam": 9, "color": GRIS, "paginas": "primera"},
        {"texto": "Nº factura:", "rect": _r(360, 128, 440, 140), "tam": 9, "color": GRIS, "paginas": "primera"},
        {"texto": "Fecha:", "rect": _r(360, 144, 440, 156), "tam": 9, "color": GRIS, "paginas": "primera"},
        {"texto": "Vencimiento:", "rect": _r(360, 160, 440, 172), "tam": 9, "color": GRIS, "paginas": "primera"},
        {"texto": "Continuación de la factura", "rect": _r(40, 40, 250, 54), "tam": 10, "color": GRIS, "paginas": "continuacion"},
        {"texto": MARCA_PRUEBA, "rect": _r(40, 786, 555, 796), "tam": 7, "color": GRIS, "alinear": 1, "paginas": "todas"},
    ],
    "campos": [
        {"campo": "emisor", "rect": _r(40, 78, 330, 96), "tam": 13, "negrita": True, "paginas": "primera"},
        {"campo": "emisor_nif", "rect": _r(108, 98, 330, 110), "tam": 9, "paginas": "primera"},
        {"campo": "cliente", "rect": _r(40, 142, 330, 158), "tam": 11, "paginas": "primera"},
        {"campo": "cliente_nif", "rect": _r(108, 160, 330, 172), "tam": 9, "paginas": "primera"},
        {"campo": "cliente_direccion", "rect": _r(40, 174, 340, 186), "tam": 8.5, "paginas": "primera"},
        {"campo": "numero", "rect": _r(440, 128, 555, 140), "tam": 9, "alinear": 2, "negrita": True, "paginas": "primera"},
        {"campo": "fecha", "rect": _r(440, 144, 555, 156), "tam": 9, "alinear": 2, "formato": "fecha", "paginas": "primera"},
        {"campo": "vencimiento", "rect": _r(440, 160, 555, 172), "tam": 9, "alinear": 2, "formato": "fecha", "paginas": "primera"},
        {"campo": "numero", "rect": _r(250, 40, 555, 54), "tam": 10, "alinear": 2, "negrita": True, "paginas": "continuacion"},
    ],
    "tabla": {
        "campo": "lineas",
        "cabecera": {"primera": 206, "continuacion": 72},
        "inicio": {"primera": 224, "continuacion": 90},
        "fin": 770,
        "alto_fila": 15,
        "tam": 8.5,
        "columnas": [
            {"campo": "orden", "titulo": "Nº", "x0": 40, "x1": 58, "alinear": 2},
            {"campo": "concepto", "titulo": "Concepto", "x0": 66, "x1": 285},
            {"campo": "cantidad", "titulo": "Ud.", "x0": 290, "x1": 318, "alinear": 2},
            {"campo": "precio_centimos", "titulo": "Precio", "x0": 322, "x1": 392, "alinear": 2, "formato": "importe"},
            {"campo": "descuento_pct", "titulo": "Dto.", "x0": 396, "x1": 430, "alinear": 2, "formato": "pct"},
            {"campo": "iva_pct", "titulo": "IVA", "x0": 434, "x1": 470, "alinear": 2, "formato": "pct"},
            {"campo": "base_centimos", "titulo": "Importe", "x0": 474, "x1": 555, "alinear": 2, "formato": "importe"},
        ],
    },
    "totales": {"rect": _r(300, 650, 555, 770), "alto_fila": 16, "x_valor": 470, "tam": 9.5},
    "paginacion": {"rect": _r(40, 800, 555, 812), "texto": "Página {n} de {total}", "tam": 8},
    "qr": {"rect": _r(475, 30, 555, 110), "paginas": "primera"},
}


def _paginas_de(regla, n, total):
    if regla == "todas":
        return True
    if regla == "primera":
        return n == 1
    if regla == "continuacion":
        return n > 1
    if regla == "ultima":
        return n == total
    raise ValueError(regla)


def _valor(r, campo, formato=None):
    v = r[campo]
    if formato == "fecha":
        return contabilidad.fecha_corta(v)
    if formato == "importe":
        return contabilidad.euros(v)
    if formato == "pct":
        return f"{v} %"
    return str(v)


def paginar(n_lineas, pres):
    """Reparte las líneas: la última página reserva espacio para el bloque de totales."""
    t = pres["tabla"]
    alto, fin, tope_totales = t["alto_fila"], t["fin"], pres["totales"]["rect"][1] - 4
    capacidad = {rol: int((fin - t["inicio"][rol]) // alto) for rol in ("primera", "continuacion")}
    capacidad_ultima = {rol: int((tope_totales - t["inicio"][rol]) // alto) for rol in ("primera", "continuacion")}
    paginas, restantes, rol = [], n_lineas, "primera"
    while True:
        if restantes <= capacidad_ultima[rol]:
            paginas.append(restantes)
            return paginas
        toma = min(restantes, capacidad[rol])
        paginas.append(toma)
        restantes -= toma
        rol = "continuacion"


def filas_totales(r, pres):
    filas = [("Base imponible", r["base_centimos"], False)]
    for d in r["desglose_iva"]:
        filas.append((f"IVA {d['iva_pct']} % s/ {contabilidad.euros(d['base_centimos'])}", d["cuota_centimos"], False))
    if r.get("retencion_centimos"):
        filas.append(("Retención", -r["retencion_centimos"], False))
    filas.append(("Total factura", r["total_centimos"], True))
    return filas


def factura_pdf(r, pres=PRESENTACION_FACTURA, fondo=None, metadatos=True):
    """Devuelve (bytes PDF, incidencias). ``fondo``: documento PyMuPDF saneado y aprobado
    con la página de primera (0) y, si existe, de continuación (1)."""
    doc = pymupdf.open()
    ancho, alto = pres["pagina"]
    reparto = paginar(len(r["lineas"]), pres)
    total_paginas = len(reparto)
    incidencias, k = [], 0
    t = pres["tabla"]
    for n, cuantas in enumerate(reparto, start=1):
        rol = "primera" if n == 1 else "continuacion"
        pagina = doc.new_page(width=ancho, height=alto)
        if fondo is not None:
            indice = 0 if rol == "primera" or fondo.page_count == 1 else 1
            pagina.show_pdf_page(pagina.rect, fondo, indice)
        lz = Lienzo(pagina, n)
        if fondo is None:
            for e in pres["estaticos"]:
                if _paginas_de(e.get("paginas", "todas"), n, total_paginas):
                    lz.texto(e["rect"], e["texto"], e.get("tam", 9), e.get("alinear", 0), e.get("negrita", False),
                             tuple(e.get("color", (0, 0, 0))), campo="estatico")
            y = t["cabecera"][rol]
            for c in t["columnas"]:
                lz.texto((c["x0"], y, c["x1"], y + 14), c["titulo"], 8.5, c.get("alinear", 0), True, ACENTO, "cabecera")
            lz.linea(40, y + 15, 555, y + 15, ACENTO, 0.8)
        for c in pres["campos"]:
            if _paginas_de(c.get("paginas", "primera"), n, total_paginas):
                lz.texto(c["rect"], _valor(r, c["campo"], c.get("formato")), c.get("tam", 10),
                         c.get("alinear", 0), c.get("negrita", False), campo=c["campo"])
        y = t["inicio"][rol]
        for linea in r[t["campo"]][k:k + cuantas]:
            for c in t["columnas"]:
                lz.texto((c["x0"], y, c["x1"], y + t["alto_fila"]), _valor(linea, c["campo"], c.get("formato")),
                         t["tam"], c.get("alinear", 0), campo=f"lineas.{c['campo']}")
            y += t["alto_fila"]
        k += cuantas
        if n == total_paginas:
            tot = pres["totales"]
            x0, y0, x1, _ = tot["rect"]
            if fondo is None:
                lz.linea(x0, y0 - 2, x1, y0 - 2, ACENTO, 0.8)
            for etiqueta, valor, negrita in filas_totales(r, pres):
                lz.texto((x0, y0, tot["x_valor"] - 6, y0 + tot["alto_fila"]), etiqueta, tot["tam"], 0, negrita,
                         campo="totales.etiqueta")
                lz.texto((tot["x_valor"], y0, x1, y0 + tot["alto_fila"]), contabilidad.euros(valor), tot["tam"], 2,
                         negrita, campo="totales")
                y0 += tot["alto_fila"]
        pag = pres["paginacion"]
        lz.texto(pag["rect"], pag["texto"].format(n=n, total=total_paginas), pag.get("tam", 8), 1, color=GRIS,
                 campo="paginacion")
        if pres.get("qr") and _paginas_de(pres["qr"].get("paginas", "primera"), n, total_paginas):
            pagina.insert_image(pymupdf.Rect(pres["qr"]["rect"]), stream=qr_png(payload_qr(r)))
        incidencias.extend(lz.incidencias)
    return _guardar(doc, r["numero"], metadatos), incidencias


def _guardar(doc, titulo, metadatos=True):
    # Metadatos mínimos y sintéticos; nada se copia del original.
    doc.set_metadata({"title": f"{titulo} · sintético", "producer": "AXActitud · datos sintéticos",
                      "creator": "AXActitud", "author": "", "subject": "", "keywords": "",
                      "creationDate": "", "modDate": ""} if metadatos else {})
    doc.del_xml_metadata()
    doc.subset_fonts()
    datos = doc.tobytes(garbage=4, deflate=True, clean=True, no_new_id=True)
    doc.close()
    return datos


# ------------------------------------------------------------------ contratos: remaquetación HTML/CSS
CSS_CONTRATO = """
* { font-family: sans-serif; }
body { font-size: 10.5pt; line-height: 1.45; }
h1 { font-size: 15pt; text-align: center; margin: 0 0 6pt 0; }
h2 { font-size: 11pt; margin: 12pt 0 4pt 0; }
p { text-align: justify; margin: 0 0 6pt 0; }
.centro { text-align: center; }
.anexo { page-break-before: always; }
table { border-collapse: collapse; width: 100%; }
td, th { border: 0.5pt solid #777; padding: 3pt; font-size: 9.5pt; text-align: left; }
"""


def html_a_pdf(html, css, cabecera, pie=MARCA_PRUEBA, titulo="", tamano="a4"):
    """Compone HTML/CSS con ``pymupdf.Story``; después añade cabecera y «Página x de n»."""
    salida = io.BytesIO()
    escritor = pymupdf.DocumentWriter(salida)
    mediabox = pymupdf.paper_rect(tamano)
    area = mediabox + (56, 64, -56, -64)
    story = pymupdf.Story(html=html, user_css=css)
    mas = True
    while mas:
        dispositivo = escritor.begin_page(mediabox)
        mas, _ = story.place(area)
        story.draw(dispositivo)
        escritor.end_page()
    escritor.close()
    doc = pymupdf.open("pdf", salida.getvalue())
    total = doc.page_count
    for n, pagina in enumerate(doc, start=1):
        pagina.wrap_contents()  # Story deja abierta una matriz con inversión vertical
        lz = Lienzo(pagina, n)
        lz.texto((56, 30, 539, 44), cabecera, 8.5, 0, color=GRIS, campo="cabecera")
        lz.texto((56, 790, 539, 802), f"Página {n} de {total}", 8, 1, color=GRIS, campo="paginacion")
        lz.texto((56, 806, 539, 816), pie, 7, 1, color=GRIS, campo="pie")
    return _guardar(doc, titulo)
