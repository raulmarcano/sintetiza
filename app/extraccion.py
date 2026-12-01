"""Lectura de documentos y aplicación de plantillas de extracción.

Una *plantilla de extracción* describe cómo se encuentra un valor en una familia de
documentos: «el importe junto a "Total factura" en la última página». Se aplica a
muestras de proveedor (alta) y a las réplicas generadas (lectura de vuelta).

Formato (JSON)::

    {"campos": {"total_centimos": {"tipo": "importe", "pagina": "ultima",
                                   "ancla": "Total factura", "region": [dx0, dy0, dx1, dy1]},
                "emisor": {"tipo": "texto", "pagina": "primera", "rect": [x0, y0, x1, y1]}},
     "tabla": {"campo": "lineas", "inicio": {"primera": y, "continuacion": y}, "fin": y,
               "fin_ancla": "Base imponible", "clave": "base_centimos",
               "columnas": {"concepto": {"x0": .., "x1": .., "tipo": "texto"}, ...}}}

``region`` es relativa a la esquina superior izquierda de la palabra ancla. Puntos PDF,
origen arriba a la izquierda; las páginas giradas se normalizan con pdfplumber.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime

import pdfplumber

from . import contabilidad

TOLERANCIA_FILA = 3.0


# ------------------------------------------------------------------ lectura
def normalizar(texto):
    """Deshace ligaduras («ﬁ» → «fi») y espacios duros. No usa NFKC completo, que
    convertiría «º» en «o» y alteraría direcciones como «3º B»."""
    texto = "".join(unicodedata.normalize("NFKC", c) if "ﬀ" <= c <= "ﬆ" else c for c in texto)
    return texto.replace("\xa0", " ").replace(" ", " ")


def leer_pdf(datos: bytes):
    """Palabras, tablas y geometría de cada página (texto digital, sin OCR)."""
    paginas = []
    with pdfplumber.open(io.BytesIO(datos)) as pdf:
        for i, p in enumerate(pdf.pages):
            palabras = p.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5,
                                       extra_attrs=["size"])
            paginas.append({
                "indice": i, "ancho": float(p.width), "alto": float(p.height),
                "rotacion": int(p.rotation or 0), "sistema": "pt, origen arriba-izquierda",
                "palabras": [{"texto": normalizar(w["text"]), "x0": round(w["x0"], 2), "x1": round(w["x1"], 2),
                              "top": round(w["top"], 2), "bottom": round(w["bottom"], 2),
                              "tam": round(w.get("size", 0), 2)} for w in palabras],
                "imagenes": len(p.images),
                "tiene_texto": bool(palabras),
            })
    return paginas


def texto_pagina(pagina):
    return " ".join(w["texto"] for w in pagina["palabras"])


def buscar_ancla(palabras, texto):
    """Primera secuencia de palabras consecutivas en la misma línea que forma ``texto``."""
    objetivo = texto.split()
    for i, w in enumerate(palabras):
        if w["texto"] != objetivo[0]:
            continue
        grupo = palabras[i:i + len(objetivo)]
        if [g["texto"] for g in grupo] == objetivo and all(abs(g["top"] - w["top"]) < TOLERANCIA_FILA for g in grupo):
            return {"x0": grupo[0]["x0"], "x1": grupo[-1]["x1"], "top": w["top"],
                    "bottom": max(g["bottom"] for g in grupo)}
    return None


def _centro_dentro(w, rect):
    cx, cy = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
    return rect[0] <= cx <= rect[2] and rect[1] <= cy <= rect[3]


def _solapa(w, rect):
    return w["x0"] < rect[2] and w["x1"] > rect[0] and w["top"] < rect[3] and w["bottom"] > rect[1]


def palabras_en(palabras, rect):
    dentro = [w for w in palabras if _centro_dentro(w, rect)]
    # Desborda: la palabra toca la región pero su centro queda fuera, o se sale del borde.
    desborda = [w for w in palabras if _solapa(w, rect) and (w not in dentro or w["x1"] > rect[2] + 1 or w["x0"] < rect[0] - 1)]
    return dentro, desborda


def unir(palabras):
    filas = []
    for w in sorted(palabras, key=lambda w: (w["top"], w["x0"])):
        if filas and abs(filas[-1][0]["top"] - w["top"]) < TOLERANCIA_FILA:
            filas[-1].append(w)
        else:
            filas.append([w])
    return " ".join(" ".join(x["texto"] for x in sorted(f, key=lambda w: w["x0"])) for f in filas)


def convertir(texto, tipo):
    texto = texto.strip()
    if tipo == "texto":
        return texto
    if tipo == "importe":
        return contabilidad.leer_importe(texto)
    if tipo == "entero":
        return int(texto.replace(".", ""))
    if tipo == "pct":
        return int(texto.replace("%", "").strip())
    if tipo == "fecha":
        for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
            try:
                return datetime.strptime(texto, formato).date().isoformat()
            except ValueError:
                pass
        raise ValueError(f"No es una fecha: {texto!r}")
    if tipo == "nif":
        return texto.replace(" ", "").replace("-", "").upper()
    raise ValueError(f"Tipo desconocido: {tipo}")


def _paginas(regla, total):
    if regla == "primera":
        return [0]
    if regla == "ultima":
        return [total - 1]
    return list(range(total))


def region_campo(spec, pagina):
    """Rectángulo absoluto de un campo en una página, o None si falta el ancla."""
    if "rect" in spec:
        return spec["rect"], None
    ancla = buscar_ancla(pagina["palabras"], spec["ancla"])
    if ancla is None:
        return None, None
    dx0, dy0, dx1, dy1 = spec["region"]
    return [ancla["x0"] + dx0, ancla["top"] + dy0, ancla["x0"] + dx1, ancla["top"] + dy1], ancla


# ------------------------------------------------------------------ aplicación
def aplicar(plantilla, paginas):
    """Devuelve {"valores", "lineas", "incidencias", "regiones"}."""
    valores, incidencias, regiones = {}, [], []
    total = len(paginas)
    for nombre, spec in plantilla.get("campos", {}).items():
        encontrado = False
        for i in _paginas(spec.get("pagina", "primera"), total):
            rect, ancla = region_campo(spec, paginas[i])
            if rect is None:
                continue
            dentro, desborda = palabras_en(paginas[i]["palabras"], rect)
            regiones.append({"campo": nombre, "pagina": i, "rect": [round(v, 2) for v in rect]})
            if desborda:
                incidencias.append({"campo": nombre, "tipo": "desborda", "pagina": i,
                                    "detalle": unir(desborda)})
            if not dentro:
                continue
            texto = unir(dentro)
            try:
                valores[nombre] = convertir(texto, spec.get("tipo", "texto"))
            except ValueError as exc:
                incidencias.append({"campo": nombre, "tipo": "formato", "pagina": i, "detalle": str(exc)})
            encontrado = True
            break
        if not encontrado and nombre not in valores:
            incidencias.append({"campo": nombre, "tipo": "ausente", "pagina": None,
                                "detalle": "ancla o valor no encontrado"
                                if spec.get("obligatorio", True) else "opcional ausente"})
    lineas = []
    tabla = plantilla.get("tabla")
    if tabla:
        lineas = _tabla(tabla, paginas, incidencias, regiones)
    return {"valores": valores, "lineas": lineas, "incidencias": incidencias, "regiones": regiones}


def _tabla(tabla, paginas, incidencias, regiones):
    lineas = []
    columnas = tabla["columnas"]
    x0 = min(c["x0"] for c in columnas.values())
    x1 = max(c["x1"] for c in columnas.values())
    for i, pagina in enumerate(paginas):
        rol = "primera" if i == 0 else "continuacion"
        y0 = tabla["inicio"][rol]
        y1 = tabla["fin"]
        if tabla.get("fin_ancla"):
            ancla = buscar_ancla(pagina["palabras"], tabla["fin_ancla"])
            if ancla and ancla["top"] > y0:
                y1 = min(y1, ancla["top"] - 2)
        rect = [x0 - 2, y0, x1 + 2, y1]
        regiones.append({"campo": tabla["campo"], "pagina": i, "rect": rect})
        dentro = [w for w in pagina["palabras"] if _centro_dentro(w, rect)]
        filas = []
        for w in sorted(dentro, key=lambda w: (w["top"], w["x0"])):
            if filas and abs(filas[-1][0]["top"] - w["top"]) < TOLERANCIA_FILA:
                filas[-1].append(w)
            else:
                filas.append([w])
        for fila in filas:
            registro, valido = {}, True
            for nombre, c in columnas.items():
                celdas = [w for w in fila if c["x0"] - 2 <= (w["x0"] + w["x1"]) / 2 <= c["x1"] + 2]
                if not celdas:
                    continue
                texto = " ".join(w["texto"] for w in sorted(celdas, key=lambda w: w["x0"]))
                try:
                    registro[nombre] = convertir(texto, c.get("tipo", "texto"))
                except ValueError as exc:
                    incidencias.append({"campo": f"{tabla['campo']}.{nombre}", "tipo": "formato",
                                        "pagina": i, "detalle": str(exc)})
                    valido = False
            if registro.get(tabla.get("clave")) is None:
                continue  # fila sin importe: cabecera repetida, notas, etc.
            if valido:
                registro["_pagina"] = i
                lineas.append(registro)
    return lineas


# ------------------------------------------------------------------ plantilla de la remaquetación
def extraccion_desde_presentacion(pres):
    """Deriva la plantilla de extracción de un diseño propio (etiquetas como anclas)."""
    estaticos = [e for e in pres["estaticos"] if e.get("paginas") == "primera"]
    campos = {}
    tipos = {"fecha": "fecha", "importe": "importe"}
    for c in pres["campos"]:
        if c.get("paginas", "primera") != "primera" or c["campo"] in campos:
            continue
        v = c["rect"]
        tipo = tipos.get(c.get("formato"), "nif" if c["campo"].endswith("_nif") else "texto")
        # Ancla: etiqueta en la misma línea a la izquierda, o la inmediatamente superior.
        etiqueta = next((e for e in estaticos if abs(e["rect"][1] - v[1]) < 2 and e["rect"][0] < v[0]), None)
        if etiqueta is None:
            etiqueta = next((e for e in sorted(estaticos, key=lambda e: -e["rect"][1])
                             if e["rect"][1] < v[1] and abs(e["rect"][0] - v[0]) < 2 and v[1] - e["rect"][1] < 60), None)
        if etiqueta and etiqueta["texto"] != "FACTURA":
            l = etiqueta["rect"]
            campos[c["campo"]] = {"tipo": tipo, "pagina": "primera", "ancla": etiqueta["texto"],
                                  "region": [v[0] - l[0] - 2, v[1] - l[1] - 3, v[2] - l[0] + 2, v[3] - l[1] + 1]}
        else:
            campos[c["campo"]] = {"tipo": tipo, "pagina": "primera", "rect": [v[0] - 2, v[1] - 2, v[2] + 2, v[3] + 2]}
    tot = pres["totales"]
    alto = tot["alto_fila"]
    region = [tot["x_valor"] - tot["rect"][0] - 2, -3, tot["rect"][2] - tot["rect"][0] + 2, alto - 2]
    campos["base_centimos"] = {"tipo": "importe", "pagina": "ultima", "ancla": "Base imponible", "region": region}
    campos["total_centimos"] = {"tipo": "importe", "pagina": "ultima", "ancla": "Total factura", "region": region}
    t = pres["tabla"]
    tipos_col = {"importe": "importe", "pct": "pct"}
    columnas = {c["campo"]: {"x0": c["x0"], "x1": c["x1"],
                             "tipo": tipos_col.get(c.get("formato"), "entero" if c["campo"] in {"orden", "cantidad"} else "texto")}
                for c in t["columnas"]}
    return {"campos": campos,
            "tabla": {"campo": t["campo"], "inicio": {k: v - 2 for k, v in t["inicio"].items()}, "fin": t["fin"],
                      "fin_ancla": "Base imponible", "clave": "base_centimos", "columnas": columnas}}


_DESGLOSE = re.compile(r"IVA (\d+) % s/ ([\d.]+,\d{2}) €")


def desglose_texto(pagina):
    """Lee «IVA 21 % s/ 1.234,56 € 259,26 €» en el bloque de totales."""
    salida = []
    for fila in _filas_texto(pagina):
        m = _DESGLOSE.search(fila)
        if m:
            resto = fila[m.end():].strip()
            salida.append({"iva_pct": int(m.group(1)), "base_centimos": contabilidad.leer_importe(m.group(2)),
                           "cuota_centimos": contabilidad.leer_importe(resto)})
    return salida


def _filas_texto(pagina):
    filas = []
    for w in sorted(pagina["palabras"], key=lambda w: (w["top"], w["x0"])):
        if filas and abs(filas[-1][0]["top"] - w["top"]) < TOLERANCIA_FILA:
            filas[-1].append(w)
        else:
            filas.append([w])
    return [" ".join(x["texto"] for x in sorted(f, key=lambda w: w["x0"])) for f in filas]
