"""Inferencia de tipos y de esquemas a partir de datos de origen.

* ``tipo_texto``: clasifica un valor leído de un documento (importe, fecha, NIF, código…).
* ``esquema_desde_tabla``: a partir de un CSV/JSON de ejemplo (pandas) propone una
  plantilla YAML que respeta tipos, rangos, frecuencias y distribuciones.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
from stdnum.es import cif, dni, nie

IMPORTE = re.compile(r"^-?\d{1,3}(\.\d{3})*,\d{2}\s?€?$|^-?\d+,\d{2}\s?€?$")
FECHA = {"%d/%m/%Y": re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%Y-%m-%d": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
         "%d-%m-%Y": re.compile(r"^\d{2}-\d{2}-\d{4}$")}
CODIGO = re.compile(r"^([A-Za-z][A-Za-z0-9\-/.]*?[^\d\s])(\d{2,})$")


def es_nif(texto):
    t = texto.replace("-", "").replace(" ", "").upper()
    return any(m.is_valid(t) for m in (dni, nie, cif))


def tipo_texto(texto: str):
    """Devuelve (tipo, detalles) para un valor visto en un documento."""
    from .formato_original import partes_fecha, partes_importe
    t = texto.strip()
    importe = partes_importe(t)
    if importe:
        return "importe", importe
    fecha = partes_fecha(t)
    if fecha:  # también «Fri 04/07/2017 11:36 AM»: se sustituye solo la fecha
        return "fecha", fecha
    if es_nif(t):
        return "nif", {"clase": "cif" if t[0].isalpha() and t[0] not in "XYZ" else "dni"}
    if re.fullmatch(r"\d{1,6}", t):
        return "entero", {}
    m = CODIGO.match(t)
    if m:
        return "codigo", {"prefijo": m.group(1), "ancho": len(m.group(2))}
    return "texto", {}


PISTAS = {"persona": ("nombre", "cliente", "titular", "arrendat", "arrendad", "persona"),
          "direccion": ("direcc", "domicilio", "calle", "inmueble"),
          "empresa": ("empresa", "proveedor", "emisor", "razon", "comercio")}


def pista_nombre(nombre: str):
    n = nombre.lower()
    for tipo, claves in PISTAS.items():
        if any(c in n for c in claves):
            return tipo
    return None


# ------------------------------------------------------------------ esquema desde datos tabulares
def _entero(serie, etiqueta, moneda=False):
    v = serie.dropna().astype("int64")
    campo = {"etiqueta": etiqueta, "tipo": "entero", "min": int(v.min()), "max": int(v.max())}
    positivos = v[v > 0]
    # Distribución sesgada (importes, cantidades): lognormal ajustada por mediana y sigma.
    if len(positivos) >= 20 and len(positivos) == len(v) and float(v.skew()) > 1:
        logs = np.log(positivos.to_numpy(dtype=float))
        campo["distribucion"] = {"tipo": "lognormal", "mediana": float(np.exp(np.median(logs))),
                                 "sigma": round(float(max(logs.std(), 0.05)), 3)}
    if moneda:
        campo["moneda"] = True
    return campo


def esquema_desde_tabla(df: pd.DataFrame, nombre="Inferida", max_categorias=25):
    campos = {}
    n = len(df)
    for col in df.columns:
        clave = re.sub(r"[^a-z0-9_]", "_", col.strip().lower()) or "campo"
        if not clave[0].isalpha():
            clave = "c_" + clave
        serie = df[col]
        etiqueta = str(col)
        no_nulos = serie.dropna()
        texto = no_nulos.astype(str).str.strip()
        unicos = texto.nunique()
        if pd.api.types.is_integer_dtype(serie) or (pd.api.types.is_float_dtype(serie) and (no_nulos % 1 == 0).all()):
            if unicos <= max_categorias and unicos < n * 0.2:
                campos[clave] = _opcion(no_nulos.astype("int64"), etiqueta)
            else:
                campos[clave] = _entero(no_nulos, etiqueta)
            continue
        if pd.api.types.is_float_dtype(serie):  # decimales: importes → céntimos enteros
            campos[clave + "_centimos"] = _entero((no_nulos * 100).round(), etiqueta, moneda=True)
            continue
        if len(texto) and texto.map(lambda t: bool(IMPORTE.match(t))).all():
            centimos = texto.str.replace(r"[^\d,-]", "", regex=True).str.replace(",", ".").astype(float) * 100
            campos[clave + "_centimos"] = _entero(centimos.round(), etiqueta, moneda=True)
            continue
        fechas = pd.to_datetime(texto, errors="coerce", dayfirst=True, format="mixed")
        if len(texto) and fechas.notna().all():
            campos[clave] = {"etiqueta": etiqueta, "tipo": "fecha", "desde": fechas.min().date().isoformat(),
                             "hasta": fechas.max().date().isoformat()}
            continue
        codigos = texto.str.extract(CODIGO)
        if len(texto) and codigos[1].notna().all() and unicos == len(texto) and codigos[0].nunique() == 1:
            campos[clave] = {"etiqueta": etiqueta, "tipo": "secuencia", "prefijo": codigos[0].iloc[0],
                             "ancho": int(codigos[1].str.len().max())}
            continue
        if len(texto) and texto.map(es_nif).mean() > 0.9:
            campos[clave] = {"etiqueta": etiqueta, "tipo": "nif",
                             "clase": "cif" if texto.str[0].str.isalpha().mean() > 0.5 else "dni"}
            continue
        pista = pista_nombre(clave)
        if pista and unicos > max_categorias:
            campos[clave] = {"etiqueta": etiqueta, "tipo": pista}
            continue
        campos[clave] = _opcion(texto, etiqueta)  # categorías con sus frecuencias observadas
    return {"nombre": nombre, "unidad": "registro", "version": 1, "campos": campos}


def _opcion(serie, etiqueta, maximo=50):
    frecuencias = serie.value_counts().head(maximo)
    valores = [v.item() if hasattr(v, "item") else str(v) for v in frecuencias.index]
    return {"etiqueta": etiqueta, "tipo": "opcion", "valores": valores,
            "pesos": [round(float(p), 6) for p in (frecuencias / frecuencias.sum())]}
