"""Esquema de datos validado con Pydantic.

Una plantilla (YAML o JSON) describe qué campos existen, cómo se relacionan y qué
valores son válidos. El motor solo genera valores tipados; cada formato de salida
decide cómo representarlos.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IDENTIFICADOR = re.compile(r"[a-z][a-z0-9_]*")
MAX_CANTIDAD = 10_000_000_000  # Límite de la solicitud: 10.000 M de registros.


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    etiqueta: str = Field(min_length=1)
    moneda: bool = False

    def get(self, clave, defecto=None):
        """Compatibilidad con las plantillas Jinja que trataban el campo como dict."""
        return getattr(self, clave, defecto)


# ---------------------------------------------------------------- identidades
class Secuencia(Base):
    tipo: Literal["secuencia"]
    prefijo: str = ""
    ancho: int = Field(1, ge=1, le=20)
    inicio: int = Field(1, ge=0)


class Persona(Base):
    """Nombre completo. ``genero`` referencia un campo previo con valores H/M."""
    tipo: Literal["persona"]
    genero: str | None = None
    modo: Literal["faker", "catalogo"] = "faker"


class Direccion(Base):
    tipo: Literal["direccion"]
    modo: Literal["faker", "catalogo"] = "faker"


class Empresa(Base):
    tipo: Literal["empresa"]
    valores: list[str] | None = None  # Catálogo cerrado; si falta, Faker es_ES.


class Nif(Base):
    """DNI (persona física) o CIF (empresa) con dígito de control válido."""
    tipo: Literal["nif"]
    clase: Literal["dni", "cif"] = "dni"


# ---------------------------------------------------------------- valores
class Opcion(Base):
    tipo: Literal["opcion"]
    valores: list[str | int] = Field(min_length=1)
    pesos: list[float] | None = None

    @model_validator(mode="after")
    def _pesos(self):
        if self.pesos is not None:
            if len(self.pesos) != len(self.valores) or min(self.pesos) < 0 or sum(self.pesos) <= 0:
                raise ValueError("pesos debe tener un peso no negativo por valor")
        return self


class Distribucion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tipo: Literal["uniforme", "lognormal"] = "uniforme"
    mediana: float | None = None  # lognormal: mediana del valor
    sigma: float = Field(0.5, gt=0)


class Rango(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    min: int
    max: int

    @model_validator(mode="after")
    def _orden(self):
        if self.min > self.max:
            raise ValueError("min no puede ser mayor que max")
        return self


class Entero(Base):
    """Entero en [min, max]. ``por`` condiciona el rango al valor de otro campo."""
    tipo: Literal["entero"]
    min: int
    max: int
    distribucion: Distribucion = Distribucion()
    por: str | None = None
    rangos: dict[str, Rango] | None = None

    @model_validator(mode="after")
    def _orden(self):
        if self.min > self.max:
            raise ValueError("min no puede ser mayor que max")
        if (self.por is None) != (self.rangos is None):
            raise ValueError("por y rangos van juntos")
        return self


class Mapa(Base):
    """Valor determinado por otro campo (p. ej. NIF del emisor elegido)."""
    tipo: Literal["mapa"]
    base: str
    valores: dict[str, str | int] = Field(min_length=1)


class Constante(Base):
    tipo: Literal["constante"]
    valor: str | int


class Fecha(Base):
    tipo: Literal["fecha"]
    desde: date
    hasta: date

    @model_validator(mode="after")
    def _orden(self):
        if self.desde > self.hasta:
            raise ValueError("desde no puede ser posterior a hasta")
        return self


class DiasDespues(Base):
    tipo: Literal["dias_despues"]
    base: str
    dias: int


class MesesDespues(Base):
    tipo: Literal["meses_despues"]
    base: str
    meses: str | int  # número o nombre de un campo entero


class Producto(Base):
    tipo: Literal["producto"]
    campos: tuple[str, str]


class Suma(Base):
    tipo: Literal["suma"]
    campos: tuple[str, str]


class Resta(Base):
    tipo: Literal["resta"]
    campos: tuple[str, str]


class Porcentaje(Base):
    """Redondeo al céntimo con ROUND_HALF_UP (o el modo del perfil de cálculo)."""
    tipo: Literal["porcentaje"]
    base: str
    tasa: str


class Genero(Base):
    tipo: Literal["genero"]
    pesos: tuple[float, float] = (0.5, 0.5)


class Tratamiento(Base):
    """«don»/«doña» derivado del género: un atributo explícito de cada parte."""
    tipo: Literal["tratamiento"]
    genero: str


class ImporteLetras(Base):
    tipo: Literal["importe_letras"]
    base: str


class FechaLarga(Base):
    tipo: Literal["fecha_larga"]
    base: str


# ---------------------------------------------------------------- documentos
class Lineas(Base):
    """Líneas de detalle de una factura o ticket."""
    tipo: Literal["lineas"]
    min: int = Field(1, ge=1)
    max: int = Field(1, ge=1, le=500)
    pesos_numero: Literal["uniforme", "pocas"] = "pocas"
    conceptos: list[str] = Field(min_length=1)
    cantidad: Rango = Rango(min=1, max=12)
    precio: Rango = Rango(min=500, max=25000)
    distribucion_precio: Distribucion = Distribucion()
    iva: Opcion = Opcion(etiqueta="IVA", tipo="opcion", valores=[21])
    descuento: Opcion = Opcion(etiqueta="Descuento", tipo="opcion", valores=[0])

    @model_validator(mode="after")
    def _orden(self):
        if self.min > self.max:
            raise ValueError("min no puede ser mayor que max")
        for v in self.iva.valores + self.descuento.valores:
            if not isinstance(v, int) or not 0 <= v <= 100:
                raise ValueError("IVA y descuento son porcentajes enteros entre 0 y 100")
        return self


class TotalLineas(Base):
    tipo: Literal["total_lineas"]
    lineas: str
    concepto: Literal["bruto", "descuento", "base", "iva", "retencion", "total"]


class DesgloseIva(Base):
    tipo: Literal["desglose_iva"]
    lineas: str


class Cambio(Base):
    """Efectivo entregado y cambio de un ticket."""
    tipo: Literal["efectivo"]
    total: str


class Devolucion(Base):
    tipo: Literal["cambio"]
    total: str
    efectivo: str


Campo = Annotated[Union[
    Secuencia, Persona, Direccion, Empresa, Nif, Opcion, Entero, Mapa, Constante, Fecha,
    DiasDespues, MesesDespues, Producto, Suma, Resta, Porcentaje, Genero, Tratamiento,
    ImporteLetras, FechaLarga, Lineas, TotalLineas, DesgloseIva, Cambio, Devolucion,
], Field(discriminator="tipo")]


class PerfilCalculo(BaseModel):
    """El redondeo pertenece a la versión de plantilla."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    redondeo: Literal["por_linea", "base_agrupada"] = "por_linea"
    modo: Literal["ROUND_HALF_UP", "ROUND_HALF_EVEN"] = "ROUND_HALF_UP"
    orden_descuentos: Literal["antes_de_impuestos"] = "antes_de_impuestos"
    retencion_pct: int = Field(0, ge=0, le=100)


class Pdf(BaseModel):
    """Estrategia de renderizado aprobada para la familia y versión."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    # Las réplicas sobre el fondo de un documento de ejemplo se hacen en app/replica.py.
    estrategia: Literal["remaquetacion"] = "remaquetacion"
    maquetador: Literal["factura", "contrato", "ticket"] = "factura"
    


class Plantilla(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    clave: str
    nombre: str
    unidad: str
    version: int = Field(1, ge=1)
    documento: str | None = None
    pdf: Pdf | None = None
    calculo: PerfilCalculo = PerfilCalculo()
    campos: dict[str, Campo]
    # Restricciones que deben cumplir todas las filas, p. ej. "fin > inicio" o
    # "total_centimos >= base_centimos". Se evalúan con pandas.eval por bloque.
    reglas: list[str] = []

    @field_validator("clave")
    @classmethod
    def _clave(cls, v):
        if not IDENTIFICADOR.fullmatch(v):
            raise ValueError("Identificador no válido")
        return v

    @field_validator("documento")
    @classmethod
    def _documento(cls, v):
        if v is not None and not re.fullmatch(r"[a-z0-9_]+\.html", v):
            raise ValueError("Nombre de documento no válido")
        return v

    @model_validator(mode="after")
    def _referencias(self):
        if not self.campos:
            raise ValueError("La plantilla no tiene campos")
        vistos = {}
        for nombre, campo in self.campos.items():
            if not IDENTIFICADOR.fullmatch(nombre):
                raise ValueError(f"Identificador no válido: {nombre}")
            for ref in referencias(campo):
                if ref not in vistos:
                    raise ValueError(f"{nombre} referencia {ref}, que no es un campo previo")
            vistos[nombre] = campo
        return self

    # ------------------------------------------------------------------ utilidades
    @property
    def escalares(self):
        return {k: c for k, c in self.campos.items() if not es_lista(c)}

    @property
    def listas(self):
        return {k: c for k, c in self.campos.items() if es_lista(c)}

    @property
    def huella(self):
        """sha256 de la especificación canónica: identifica la versión exacta."""
        datos = self.model_dump(mode="json")
        return hashlib.sha256(json.dumps(datos, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def es_lista(campo):
    return campo.tipo in {"lineas", "desglose_iva"}


def referencias(campo):
    refs = []
    for atributo in ("base", "tasa", "genero", "lineas", "total", "efectivo", "por"):
        valor = getattr(campo, atributo, None)
        if isinstance(valor, str):
            refs.append(valor)
    if campo.tipo == "meses_despues" and isinstance(campo.meses, str):
        refs.append(campo.meses)
    if campo.tipo in {"producto", "suma", "resta"}:
        refs.extend(campo.campos)
    return refs


class Solicitud(BaseModel):
    """Solicitud de generación recibida por el frontal o por un trabajo."""
    model_config = ConfigDict(extra="forbid")
    plantilla: str
    cantidad: int = Field(ge=1, le=MAX_CANTIDAD)
    semilla: int = Field(ge=0, lt=2**63)
