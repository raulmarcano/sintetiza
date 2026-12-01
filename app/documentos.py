"""Genera y verifica cada documento PDF antes de publicarlo en el lote."""
from __future__ import annotations

from functools import lru_cache

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import contabilidad, extraccion, render_pdf, verificar
from .motor import RAIZ

ROLES = {
    ("arrendador", "H"): "el arrendador", ("arrendador", "M"): "la arrendadora",
    ("arrendatario", "H"): "el arrendatario", ("arrendatario", "M"): "la arrendataria",
}


def entorno():
    env = Environment(loader=FileSystemLoader(RAIZ / "templates"), autoescape=select_autoescape(["html"]))
    env.filters["euros"] = contabilidad.euros
    env.filters["fecha_corta"] = contabilidad.fecha_corta
    env.globals["rol"] = lambda parte, genero, mayuscula=False: (
        ROLES[(parte, genero)].capitalize() if mayuscula else ROLES[(parte, genero)])
    return env


@lru_cache(maxsize=1)
def _env():
    return entorno()


@lru_cache(maxsize=1)
def extraccion_factura_defecto():
    return extraccion.extraccion_desde_presentacion(render_pdf.PRESENTACION_FACTURA)


def pdf(plantilla, r):
    """Devuelve (bytes, incidencias de maquetación)."""
    maquetador = plantilla.pdf.maquetador
    if maquetador == "factura":
        return render_pdf.factura_pdf(r)
    if maquetador == "contrato":
        html = _env().get_template("documentos/contrato_pdf.html").render(r=r)
        cabecera = f"Contrato de arrendamiento · Ref. {r['referencia']}"
        return render_pdf.html_a_pdf(html, render_pdf.CSS_CONTRATO, cabecera, titulo=r["referencia"]), []
    raise ValueError(f"Sin maquetador PDF para {maquetador}")


def pdf_verificado(plantilla, r):
    """Genera el PDF y lo lee de vuelta con lectores independientes."""
    datos, incidencias = pdf(plantilla, r)
    fallos = [f"maquetación: {i.campo} {i.tipo} ({i.detalle})" for i in incidencias if i.tipo == "desborda"]
    if plantilla.pdf.maquetador == "factura":
        fallos += verificar.verificar_factura(datos, r, extraccion_factura_defecto())
    elif plantilla.pdf.maquetador == "contrato":
        fallos += verificar.verificar_contrato(datos, r)
    return datos, fallos
