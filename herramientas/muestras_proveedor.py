"""Muestras sustitutas de proveedor para ensayar el alta y el saneado.

Negocio debe aportar las facturas reales (dos de configuración, una reservada y una
ajena al diseño). Mientras tanto, este script crea originales ficticios con un diseño
de proveedor distinto del maquetador propio y con *valores testigo* en todos los
lugares donde un PDF puede conservar información:

texto visible, capa OCR invisible, formulario (valor y valor por defecto), metadatos
/Info y XMP, anotación, adjunto, marcador, enlace, JavaScript, revisión incremental,
firma dibujada, sello y QR.

    python herramientas/muestras_proveedor.py <carpeta_destino>
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pymupdf
import qrcode

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from app import contabilidad  # noqa: E402

VERDE = (0.13, 0.45, 0.30)
HELV, NEGRITA = pymupdf.Font("helv"), pymupdf.Font("hebo")
CONCEPTOS = ["Tornillería inox M6", "Cable flexible 2,5 mm", "Guantes de nitrilo", "Cinta americana",
             "Brocas HSS juego", "Silicona neutra", "Tacos nylon 8 mm", "Disco de corte 125 mm"]


def texto(pagina, x, y, s, tam=9, negrita=False, color=(0, 0, 0), derecha=None, modo=0):
    f = NEGRITA if negrita else HELV
    if derecha is not None:
        x = derecha - f.text_length(s, tam)
    tw = pymupdf.TextWriter(pagina.rect, color=color)
    tw.append((x, y), s, font=f, fontsize=tam)
    tw.write_text(pagina, render_mode=modo)


def _dni(n):
    return f"{n:08d}{'TRWAGMYFPDXBNJZSQVHLCKE'[n % 23]}"


def lineas_aleatorias(rng, n):
    salida = []
    for i in range(n):
        cantidad, precio = rng.randint(1, 20), rng.randint(95, 9000)
        dto, iva = rng.choice([0, 0, 0, 5, 10]), rng.choice([21, 21, 21, 10])
        salida.append({"orden": i + 1, "concepto": rng.choice(CONCEPTOS), "cantidad": cantidad,
                       "precio_centimos": precio, "descuento_pct": dto, "iva_pct": iva})
    return salida


class Perfil:
    redondeo, modo, retencion_pct = "por_linea", "ROUND_HALF_UP", 0


def factura_original(datos, version=1, filas_por_pagina=26, escaneada=False):
    """Diseño «Aliso v1» (o v2 con etiquetas y geometría cambiadas)."""
    tot = contabilidad.calcular_lineas(datos["lineas"], Perfil)
    doc = pymupdf.open()
    lineas = datos["lineas"]
    bloques = [lineas[i:i + filas_por_pagina] for i in range(0, len(lineas), filas_por_pagina)] or [[]]
    dy = 0 if version == 1 else 30
    etiqueta_num = "Factura nº" if version == 1 else "Nº factura"
    etiqueta_total = "Total factura" if version == 1 else "TOTAL A PAGAR"
    for n, bloque in enumerate(bloques, start=1):
        p = doc.new_page(width=595.28, height=841.89)
        ultima = n == len(bloques)
        if n == 1:
            p.draw_rect(pymupdf.Rect(40, 40, 90, 90), color=VERDE, fill=VERDE)
            texto(p, 47, 70, "ALISO", 11, True, (1, 1, 1))
            texto(p, 100, 55, "Aliso Suministros SL", 14, True, VERDE)
            texto(p, 100, 68, "Polígono Las Eras, nave 4 · 46980 Paterna (Valencia)", 8.5)
            texto(p, 100, 80, "NIF B12345674 · Tel. 961 000 000", 8.5)
            texto(p, 400, 55 + dy, "FACTURA", 18, True, VERDE)
            texto(p, 400, 75 + dy, etiqueta_num, 9, color=(0.4, 0.4, 0.4))
            texto(p, 470, 75 + dy, datos["numero"], 9, True)
            texto(p, 400, 89 + dy, "Fecha", 9, color=(0.4, 0.4, 0.4))
            texto(p, 470, 89 + dy, contabilidad.fecha_corta(datos["fecha"]), 9)
            texto(p, 40, 125 + dy, "Cliente", 9, True, VERDE)
            texto(p, 40, 139 + dy, datos["cliente"], 10)
            texto(p, 40, 153 + dy, "NIF/CIF", 8.5, color=(0.4, 0.4, 0.4))
            texto(p, 90, 153 + dy, datos["cliente_nif"], 8.5)
            texto(p, 40, 167 + dy, "Dirección", 8.5, color=(0.4, 0.4, 0.4))
            texto(p, 90, 167 + dy, datos["cliente_direccion"], 8.5)
            y0 = 200 + dy
        else:
            texto(p, 40, 55, "Aliso Suministros SL", 11, True, VERDE)
            texto(p, 330, 55, f"{etiqueta_num} {datos['numero']} (continuación)", 9, derecha=555)
            y0 = 80
        for x, titulo, der in ((40, "Descripción", None), (0, "Cant.", 330), (0, "Precio", 400), (0, "Dto.", 435),
                               (0, "IVA", 470), (0, "Importe", 555)):
            texto(p, x, y0, titulo, 8.5, True, VERDE, derecha=der)
        p.draw_line((40, y0 + 4), (555, y0 + 4), color=VERDE, width=0.8)
        y = y0 + 18
        for l in bloque:
            base = l["cantidad"] * l["precio_centimos"]
            base -= contabilidad.redondear_centimos(base * l["descuento_pct"], 100)
            texto(p, 40, y, l["concepto"], 8.5)
            texto(p, 0, y, str(l["cantidad"]), 8.5, derecha=330)
            texto(p, 0, y, contabilidad.euros(l["precio_centimos"]), 8.5, derecha=400)
            texto(p, 0, y, f"{l['descuento_pct']} %", 8.5, derecha=435)
            texto(p, 0, y, f"{l['iva_pct']} %", 8.5, derecha=470)
            texto(p, 0, y, contabilidad.euros(base), 8.5, derecha=555)
            y += 14
        if ultima:
            yt = 670 + (0 if version == 1 else -20)
            p.draw_line((330, yt - 12), (555, yt - 12), color=VERDE, width=0.8)
            texto(p, 330, yt, "Base imponible", 9)
            texto(p, 0, yt, contabilidad.euros(tot["base"]), 9, derecha=555)
            for d in tot["desglose"]:
                yt += 14
                texto(p, 330, yt, f"IVA {d['iva_pct']} % s/ {contabilidad.euros(d['base_centimos'])}", 9)
                texto(p, 0, yt, contabilidad.euros(d["cuota_centimos"]), 9, derecha=555)
            yt += 16
            texto(p, 330, yt, etiqueta_total, 10, True)
            texto(p, 0, yt, contabilidad.euros(tot["total"]), 10, True, derecha=555)
            # Firma dibujada, sello y QR con datos personales: no autorizados.
            forma = p.new_shape()
            forma.draw_bezier((60, 740), (90, 700), (120, 770), (150, 720))
            forma.draw_bezier((150, 720), (170, 700), (180, 760), (200, 730))
            forma.finish(color=(0.1, 0.1, 0.5), width=1.4)
            forma.commit()
            texto(p, 60, 775, f"Firmado: {datos['firmante']} (Administración)", 7.5)
            p.draw_rect(pymupdf.Rect(220, 700, 310, 735), color=(0.8, 0.1, 0.1), width=1.5)
            texto(p, 232, 723, "PAGADO", 14, True, (0.8, 0.1, 0.1))
            img = qrcode.make(f"{datos['numero']}|{datos['cliente_nif']}|{datos['cliente']}", border=2)
            import io
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            p.insert_image(pymupdf.Rect(40, 600, 110, 670), stream=buf.getvalue())
        texto(p, 0, 805, f"Página {n} de {len(bloques)}", 8, derecha=330)
        texto(p, 40, 820, "Aliso Suministros SL · Inscrita en el Registro Mercantil de Valencia", 6.5,
              color=(0.4, 0.4, 0.4))
        # Capa invisible (como la de un OCR) con un testigo.
        texto(p, 40, 830, datos["testigos"]["ocr_invisible"], 6, modo=3)
    if escaneada:
        doc = _como_escaneo(doc, datos)
    return _ocultos(doc, datos), tot


def _como_escaneo(doc, datos):
    """Imagen de página + capa OCR invisible, como produce un escáner."""
    nuevo = pymupdf.open()
    for p in doc:
        pix = p.get_pixmap(dpi=150)
        q = nuevo.new_page(width=p.rect.width, height=p.rect.height)
        q.insert_image(q.rect, pixmap=pix)
        for bloque in p.get_text("words"):
            x0, y0, x1, y1, palabra = bloque[:5]
            texto(q, x0, y1 - 1.5, palabra, max(4, (y1 - y0) * 0.8), modo=3)
    return nuevo


def _ocultos(doc, datos):
    t = datos["testigos"]
    p0 = doc[0]
    doc.set_metadata({"author": t["meta_autor"], "title": f"Factura {datos['numero']} {datos['cliente']}",
                      "subject": "Factura", "keywords": t["meta_clave"], "creator": "ERP Aliso 7.2",
                      "producer": "ERP Aliso 7.2"})
    doc.set_xml_metadata(f'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
                         f'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                         f'<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>{t["xmp"]}'
                         f'</dc:creator></rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')
    w = pymupdf.Widget()
    w.field_name, w.field_type = "observaciones", pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(360, 780, 555, 795)
    w.field_value = t["formulario"]
    w.text_fontsize = 7
    p0.add_widget(w)
    nota = p0.add_text_annot((560, 40), t["anotacion"])
    nota.set_info(title=datos["firmante"])
    nota.update()
    doc.embfile_add("pedido.txt", f"Pedido del cliente {datos['cliente']} · {t['adjunto']}".encode(), "pedido.txt")
    doc.set_toc([[1, t["marcador"], 1]])
    p0.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(100, 45, 250, 58),
                    "uri": f"https://intranet.invalid/clientes/{t['enlace']}"})
    js = doc.get_new_xref()
    doc.update_object(js, f"<< /S /JavaScript /JS (app.alert\\('{t['javascript']}'\\);) >>")
    doc.xref_set_key(doc.pdf_catalog(), "OpenAction", f"{js} 0 R")
    datos_pdf = doc.tobytes(garbage=0)
    doc.close()
    # Revisión incremental: la versión anterior conserva una observación testigo.
    doc = pymupdf.open("pdf", datos_pdf)
    texto(doc[0], 360, 776, "Obs.: " + t["revision"], 6.5)
    intermedio = doc.tobytes()
    doc.close()
    destino = Path(datos["_ruta"])
    destino.write_bytes(intermedio)
    doc = pymupdf.open(destino)
    doc[0].add_redact_annot(pymupdf.Rect(355, 768, 555, 779))
    doc[0].apply_redactions()
    doc.saveIncr()
    doc.close()
    return destino.read_bytes()


def factura_ajena(datos, ruta):
    """Otro proveedor con un diseño distinto (debe provocar abstención)."""
    doc = pymupdf.open()
    p = doc.new_page(width=595.28, height=841.89)
    texto(p, 40, 60, "TALLER BRUMA SL", 16, True, (0.3, 0.2, 0.5))
    texto(p, 40, 76, "CIF B87654321 · Calle Niebla 3, 33201 Gijón", 8.5)
    texto(p, 380, 60, "Documento:", 9)
    texto(p, 450, 60, datos["numero"], 9, True)
    texto(p, 380, 74, "Emitido el", 9)
    texto(p, 450, 74, contabilidad.fecha_corta(datos["fecha"]), 9)
    texto(p, 40, 120, f"Cliente: {datos['cliente']} ({datos['cliente_nif']})", 9)
    y = 170
    for l in datos["lineas"]:
        texto(p, 40, y, f"{l['cantidad']} x {l['concepto']}", 9)
        texto(p, 0, y, contabilidad.euros(l["cantidad"] * l["precio_centimos"]), 9, derecha=555)
        y += 14
    tot = contabilidad.calcular_lineas(datos["lineas"], Perfil)
    texto(p, 380, y + 20, "Importe total", 10, True)
    texto(p, 0, y + 20, contabilidad.euros(tot["total"]), 10, True, derecha=555)
    doc.save(ruta)
    return tot


def principal(destino):
    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20250301)
    casos = {
        "aliso-configuracion-1": {"version": 1, "lineas": 6},
        "aliso-configuracion-2": {"version": 1, "lineas": 34},  # dos páginas: fondo de continuación
        "aliso-reservada": {"version": 1, "lineas": 9},
        "aliso-v2": {"version": 2, "lineas": 5},
        "aliso-escaneada": {"version": 1, "lineas": 4, "escaneada": True},
    }
    nombres = ["Rosalía Benet Quintana", "Ezequiel Montoro Valls", "Catalina Ferrer Ugarte", "Damián Iturbe Sáez",
               "Begoña Lladó Carmona", "Teodoro Arrieta Gil"]
    direcciones = ["Calle de la Paz, 14, 3º B, 46003 Valencia", "Avenida del Puerto, 220, 46023 Valencia",
                   "Plaza Mayor, 2, 12001 Castellón de la Plana", "Calle Real, 7, 03001 Alicante",
                   "Camino Viejo, 31, 46980 Paterna", "Calle Sol, 9, 1º A, 46100 Burjassot"]
    resumen = {}
    for i, (clave, caso) in enumerate(casos.items()):
        sufijo = clave.split("-", 1)[1].upper().replace("-", "")
        datos = {
            "numero": f"A-2025/{rng.randint(100, 999):04d}", "fecha": f"2025-0{rng.randint(1, 9)}-{rng.randint(10, 28)}",
            "cliente": nombres[i], "cliente_nif": _dni(rng.randint(10_000_000, 99_999_999)),
            "cliente_direccion": direcciones[i], "firmante": f"Firmante {nombres[-1 - i].split()[0]} Ortega",
            "lineas": lineas_aleatorias(rng, caso["lineas"]),
            "testigos": {k: f"TESTIGO-{k.upper().replace('_', '-')}-{sufijo}" for k in (
                "ocr_invisible", "meta_autor", "meta_clave", "xmp", "formulario", "anotacion", "adjunto",
                "marcador", "enlace", "javascript", "revision")},
            "_ruta": str(destino / f"{clave}.pdf"),
        }
        _, tot = factura_original(datos, caso["version"], escaneada=caso.get("escaneada", False))
        resumen[clave] = {"archivo": f"{clave}.pdf", "personales": [datos["numero"], datos["cliente"], datos["cliente_nif"],
                          datos["cliente_direccion"], datos["firmante"]],
                          "testigos": list(datos["testigos"].values())}
        if clave == "aliso-reservada":
            # Referencia manual: debe anotarla una persona ANTES de ajustar la plantilla.
            # Aquí se deja precalculada solo para el ensayo automático del flujo.
            (destino / "aliso-reservada.anotacion.json").write_text(json.dumps({
                "anotado_por": "PENDIENTE: QA debe anotar y firmar esta referencia",
                "valores": {"numero": datos["numero"], "fecha": datos["fecha"], "cliente": datos["cliente"],
                            "cliente_nif": datos["cliente_nif"], "cliente_direccion": datos["cliente_direccion"],
                            "base_centimos": tot["base"], "total_centimos": tot["total"]},
                "lineas": len(datos["lineas"]),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
    ajena = {"numero": "PB-88123", "fecha": "2025-04-11", "cliente": "Hortensia Vela Ruiz",
             "cliente_nif": "71234567K", "lineas": lineas_aleatorias(rng, 3)}
    factura_ajena(ajena, destino / "ajena-bruma.pdf")
    resumen["ajena-bruma"] = {"archivo": "ajena-bruma.pdf", "personales": [ajena["cliente"], ajena["cliente_nif"]],
                              "testigos": []}
    (destino / "testigos.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
    return resumen


if __name__ == "__main__":
    principal(sys.argv[1] if len(sys.argv) > 1 else RAIZ / "datos" / "muestras-ensayo")
