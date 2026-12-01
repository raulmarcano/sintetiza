"""Motor de generación por bloques.

* Las filas se agrupan en particiones lógicas de ``TAMANO_PARTICION``. La fila global
  ``k`` pertenece siempre a la misma partición, sea cual sea el número de trabajadores.
* ``SeedSequence(semilla, spawn_key=(partición, campo))`` deriva una subsemilla estable
  para cada par partición/campo. Cada partición usa su propia instancia de Faker.
* Todas las extracciones son secuenciales por elemento, de modo que las primeras ``n``
  filas de una partición no dependen de cuántas se pidan (vista previa = lote).
* Cada bloque se valida entero: límites, fechas, relaciones y desbordamientos.
"""
from __future__ import annotations

import json
import platform
import zlib
import sys
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import faker as faker_pkg
import numpy as np
import yaml
from faker import Faker
from pydantic import ValidationError
from stdnum.es import cif as std_cif

from . import contabilidad
from .contabilidad import euros  # noqa: F401  (filtro reexportado)
from .esquema import Plantilla

RAIZ = Path(__file__).resolve().parent
TAMANO_PARTICION = 10_000
SEGURO_JSON = 2**53  # Enteros representables sin pérdida en JSON/JavaScript.
LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"

# Código INE, provincia y capital: el código postal comienza por el código de provincia.
PROVINCIAS = (
    ("01", "Álava", "Vitoria-Gasteiz"), ("02", "Albacete", "Albacete"), ("03", "Alicante", "Alicante"),
    ("04", "Almería", "Almería"), ("05", "Ávila", "Ávila"), ("06", "Badajoz", "Badajoz"),
    ("07", "Illes Balears", "Palma"), ("08", "Barcelona", "Barcelona"), ("09", "Burgos", "Burgos"),
    ("10", "Cáceres", "Cáceres"), ("11", "Cádiz", "Cádiz"), ("12", "Castellón", "Castellón de la Plana"),
    ("13", "Ciudad Real", "Ciudad Real"), ("14", "Córdoba", "Córdoba"), ("15", "A Coruña", "A Coruña"),
    ("16", "Cuenca", "Cuenca"), ("17", "Girona", "Girona"), ("18", "Granada", "Granada"),
    ("19", "Guadalajara", "Guadalajara"), ("20", "Gipuzkoa", "Donostia-San Sebastián"),
    ("21", "Huelva", "Huelva"), ("22", "Huesca", "Huesca"), ("23", "Jaén", "Jaén"), ("24", "León", "León"),
    ("25", "Lleida", "Lleida"), ("26", "La Rioja", "Logroño"), ("27", "Lugo", "Lugo"),
    ("28", "Madrid", "Madrid"), ("29", "Málaga", "Málaga"), ("30", "Murcia", "Murcia"),
    ("31", "Navarra", "Pamplona"), ("32", "Ourense", "Ourense"), ("33", "Asturias", "Oviedo"),
    ("34", "Palencia", "Palencia"), ("35", "Las Palmas", "Las Palmas de Gran Canaria"),
    ("36", "Pontevedra", "Pontevedra"), ("37", "Salamanca", "Salamanca"),
    ("38", "Santa Cruz de Tenerife", "Santa Cruz de Tenerife"), ("39", "Cantabria", "Santander"),
    ("40", "Segovia", "Segovia"), ("41", "Sevilla", "Sevilla"), ("42", "Soria", "Soria"),
    ("43", "Tarragona", "Tarragona"), ("44", "Teruel", "Teruel"), ("45", "Toledo", "Toledo"),
    ("46", "Valencia", "Valencia"), ("47", "Valladolid", "Valladolid"), ("48", "Bizkaia", "Bilbao"),
    ("49", "Zamora", "Zamora"), ("50", "Zaragoza", "Zaragoza"), ("51", "Ceuta", "Ceuta"),
    ("52", "Melilla", "Melilla"),
)
TAMANO_CATALOGO = 4096


class ErrorValidacion(ValueError):
    pass


# ------------------------------------------------------------------ carga
def cargar_archivo(ruta, clave=None):
    ruta = Path(ruta)
    contenido = ruta.read_text(encoding="utf-8")
    datos = json.loads(contenido) if ruta.suffix == ".json" else yaml.safe_load(contenido)
    try:
        plantilla = Plantilla(clave=clave or ruta.stem, **datos)
    except (ValidationError, TypeError) as exc:
        raise ValueError(f"Plantilla no válida en {ruta.name}: {exc}") from None
    # Detecta rangos, relaciones o reglas imposibles al cargar.
    generar_particion(plantilla, 0, 0, min(TAMANO_PARTICION, 200))
    return plantilla


def directorios_plantillas():
    import os
    usuario = Path(os.environ.get("AXActitud_DATOS", RAIZ.parent / "datos")) / "plantillas"
    return [RAIZ / "plantillas", usuario]


def cargar(directorios=None):
    """Plantillas integradas (app/plantillas) y del usuario (datos/plantillas)."""
    if directorios is None:
        directorios = directorios_plantillas()
    elif isinstance(directorios, (str, Path)):
        directorios = [directorios]
    catalogo = {}
    for directorio in directorios:
        if not Path(directorio).exists():
            continue
        for ruta in sorted(Path(directorio).iterdir()):
            if ruta.suffix not in {".yaml", ".yml", ".json"} or ruta.name.startswith("."):
                continue
            if ruta.stem in catalogo:
                raise ValueError(f"Plantilla duplicada: {ruta.name}")
            catalogo[ruta.stem] = cargar_archivo(ruta)
    return catalogo


# ------------------------------------------------------------------ semillas
def _semilla(semilla, *clave):
    return np.random.SeedSequence(semilla, spawn_key=tuple(clave))


def _rng(semilla, *clave):
    return np.random.Generator(np.random.PCG64(_semilla(semilla, *clave)))


def _faker(semilla, *clave):
    f = Faker("es_ES")
    f.seed_instance(int(_semilla(semilla, *clave).generate_state(1, np.uint64)[0]))
    return f


CATALOGO = 2**32 - 1  # Clave de partición reservada a los catálogos muestreados.


@lru_cache(maxsize=64)
def _catalogo(semilla, indice, clase):
    f = _faker(semilla, CATALOGO, indice)
    rng = _rng(semilla, CATALOGO, indice)
    if clase == "direccion":
        return tuple(_direccion(f, rng) for _ in range(TAMANO_CATALOGO))
    metodo = {"H": f.first_name_male, "M": f.first_name_female, None: f.first_name}[clase]
    return tuple(f"{metodo()} {f.last_name()} {f.last_name()}" for _ in range(TAMANO_CATALOGO))


def _direccion(f, rng):
    codigo, provincia, capital = PROVINCIAS[int(rng.integers(len(PROVINCIAS)))]
    cp = f"{codigo}{int(rng.integers(1, 100)):03d}"
    piso = f", {int(rng.integers(1, 9))}º {'ABCD'[int(rng.integers(4))]}" if rng.random() < 0.6 else ""
    return f"{f.street_name()}, {int(rng.integers(1, 200))}{piso}, {cp} {capital} ({provincia})"


# ------------------------------------------------------------------ generadores
class Contexto:
    def __init__(self, plantilla, semilla, particion, n):
        self.plantilla, self.semilla, self.particion, self.n = plantilla, semilla, particion, n
        self.inicio = particion * TAMANO_PARTICION  # índice global (base 0) de la primera fila
        self.columnas = {}
        self.totales = {}

    def rng(self, indice, sub=0):
        return _rng(self.semilla, self.particion, indice, sub)

    def faker(self, indice):
        return _faker(self.semilla, self.particion, indice, 99)


def clave_campo(plantilla, nombre):
    """Clave estable de un campo: no cambia al insertar o reordenar otros campos."""
    return zlib.crc32(f"{plantilla.clave}.{nombre}".encode())


def _uniforme_entero(u, minimo, maximo):
    return minimo + np.floor(u * (maximo - minimo + 1)).astype(np.int64)


def _enteros(rng, n, minimo, maximo, dist):
    if dist.tipo == "lognormal":
        mediana = dist.mediana or (minimo + maximo) / 2
        z = rng.standard_normal(n)
        return np.clip(np.rint(mediana * np.exp(dist.sigma * z)), minimo, maximo).astype(np.int64)
    return _uniforme_entero(rng.random(n), minimo, maximo)


def _elegir(rng, n, opcion):
    p = None
    if opcion.pesos:
        p = np.asarray(opcion.pesos, dtype=float)
        p = p / p.sum()
    return rng.choice(len(opcion.valores), size=n, p=p)


def _operar(a, b, op):
    return [op(x, y) for x, y in zip(a, b)]  # Enteros de Python: sin desbordamiento silencioso.


def _sumar_meses(iso, meses):
    d = date.fromisoformat(iso)
    total = d.month - 1 + meses
    anio, mes = d.year + total // 12, total % 12 + 1
    dias_mes = (date(anio + mes // 12, mes % 12 + 1, 1) - timedelta(days=1)).day
    return date(anio, mes, min(d.day, dias_mes)).isoformat()


def _columna(nombre, campo, indice, ctx):
    n, col, plantilla = ctx.n, ctx.columnas, ctx.plantilla
    t = campo.tipo
    if t == "secuencia":
        primero = ctx.inicio + campo.inicio
        return [f"{campo.prefijo}{i:0{campo.ancho}d}" for i in range(primero, primero + n)]
    if t == "persona":
        generos = col[campo.genero] if campo.genero else [None] * n
        if campo.modo == "catalogo":
            idx = ctx.rng(indice).integers(TAMANO_CATALOGO, size=n).tolist()
            return [_catalogo(ctx.semilla, indice, g)[i] for g, i in zip(generos, idx)]
        f = ctx.faker(indice)
        nombres = {"H": f.first_name_male, "M": f.first_name_female, None: f.first_name}
        return [f"{nombres[g]()} {f.last_name()} {f.last_name()}" for g in generos]
    if t == "direccion":
        if campo.modo == "catalogo":
            cat = _catalogo(ctx.semilla, indice, "direccion")
            return [cat[i] for i in ctx.rng(indice).integers(TAMANO_CATALOGO, size=n).tolist()]
        f, rng = ctx.faker(indice), ctx.rng(indice)
        return [_direccion(f, rng) for _ in range(n)]
    if t == "empresa":
        if campo.valores:
            return [campo.valores[i] for i in ctx.rng(indice).integers(len(campo.valores), size=n).tolist()]
        f = ctx.faker(indice)
        return [f.company() for _ in range(n)]
    if t == "nif":
        rng = ctx.rng(indice)
        if campo.clase == "dni":
            numeros = rng.integers(0, 100_000_000, size=n).tolist()
            return [f"{x:08d}{LETRAS_DNI[x % 23]}" for x in numeros]
        letras = rng.choice(list("ABG"), size=n).tolist()
        numeros = rng.integers(0, 10_000_000, size=n).tolist()
        return [f"{l}{x:07d}{std_cif.calc_check_digits(f'{l}{x:07d}')[0]}" for l, x in zip(letras, numeros)]
    if t == "opcion":
        return [campo.valores[i] for i in _elegir(ctx.rng(indice), n, campo).tolist()]
    if t == "genero":
        p = np.asarray(campo.pesos) / sum(campo.pesos)
        return [("H", "M")[i] for i in ctx.rng(indice).choice(2, size=n, p=p).tolist()]
    if t == "entero":
        rng = ctx.rng(indice)
        if campo.por:
            u = rng.random(n)
            rangos = campo.rangos
            minimos = np.array([rangos[str(v)].min if str(v) in rangos else campo.min for v in col[campo.por]])
            maximos = np.array([rangos[str(v)].max if str(v) in rangos else campo.max for v in col[campo.por]])
            return (minimos + np.floor(u * (maximos - minimos + 1)).astype(np.int64)).tolist()
        return _enteros(rng, n, campo.min, campo.max, campo.distribucion).tolist()
    if t == "mapa":
        try:
            return [campo.valores[str(v)] for v in col[campo.base]]
        except KeyError as exc:
            raise ErrorValidacion(f"{nombre}: sin valor para {exc}") from None
    if t == "constante":
        return [campo.valor] * n
    if t == "fecha":
        dias = (campo.hasta - campo.desde).days
        inicio = np.datetime64(campo.desde.isoformat(), "D")
        return (inicio + ctx.rng(indice).integers(0, dias + 1, size=n).astype("timedelta64[D]")).astype(str).tolist()
    if t == "dias_despues":
        return (np.array(col[campo.base], dtype="datetime64[D]") + np.timedelta64(campo.dias, "D")).astype(str).tolist()
    if t == "meses_despues":
        meses = col[campo.meses] if isinstance(campo.meses, str) else [campo.meses] * n
        return [_sumar_meses(d, m) for d, m in zip(col[campo.base], meses)]
    if t == "producto":
        return _operar(col[campo.campos[0]], col[campo.campos[1]], lambda x, y: x * y)
    if t == "suma":
        return _operar(col[campo.campos[0]], col[campo.campos[1]], lambda x, y: x + y)
    if t == "resta":
        return _operar(col[campo.campos[0]], col[campo.campos[1]], lambda x, y: x - y)
    if t == "porcentaje":
        modo = plantilla.calculo.modo
        return [contabilidad.redondear_centimos(b * r, 100, modo) for b, r in zip(col[campo.base], col[campo.tasa])]
    if t == "tratamiento":
        return [{"H": "don", "M": "doña"}[g] for g in col[campo.genero]]
    if t == "importe_letras":
        return [contabilidad.importe_en_letras(v) for v in col[campo.base]]
    if t == "fecha_larga":
        return [contabilidad.fecha_larga(v) for v in col[campo.base]]
    if t == "lineas":
        return _lineas(nombre, campo, indice, ctx)
    if t == "total_lineas":
        return [tot[campo.concepto] for tot in ctx.totales[campo.lineas]]
    if t == "desglose_iva":
        return [tot["desglose"] for tot in ctx.totales[campo.lineas]]
    if t == "efectivo":
        return _efectivo(col[campo.total], ctx.rng(indice))
    if t == "cambio":
        return _operar(col[campo.efectivo], col[campo.total], lambda x, y: x - y)
    raise ValueError(f"Tipo de campo desconocido: {t}")


def _lineas(nombre, campo, indice, ctx):
    n = ctx.n
    rng_n = ctx.rng(indice, 0)
    if campo.pesos_numero == "pocas":
        # Mayoría de facturas cortas y una cola de documentos de varias páginas.
        cuantas = np.clip(campo.min - 1 + rng_n.geometric(0.09, size=n), campo.min, campo.max)
    else:
        cuantas = rng_n.integers(campo.min, campo.max + 1, size=n)
    total = int(cuantas.sum())
    conceptos = ctx.rng(indice, 1).integers(len(campo.conceptos), size=total).tolist()
    cantidades = _uniforme_entero(ctx.rng(indice, 2).random(total), campo.cantidad.min, campo.cantidad.max).tolist()
    precios = _enteros(ctx.rng(indice, 3), total, campo.precio.min, campo.precio.max,
                       campo.distribucion_precio).tolist()
    ivas = [campo.iva.valores[i] for i in _elegir(ctx.rng(indice, 4), total, campo.iva).tolist()]
    descuentos = [campo.descuento.valores[i] for i in _elegir(ctx.rng(indice, 5), total, campo.descuento).tolist()]
    filas_, totales, k = [], [], 0
    for c in cuantas.tolist():
        lineas = [{"orden": j + 1, "concepto": campo.conceptos[conceptos[k + j]], "cantidad": cantidades[k + j],
                   "precio_centimos": precios[k + j], "descuento_pct": descuentos[k + j], "iva_pct": ivas[k + j]}
                  for j in range(c)]
        k += c
        totales.append(contabilidad.calcular_lineas(lineas, ctx.plantilla.calculo))
        filas_.append(lineas)
    ctx.totales[nombre] = totales
    return filas_


def _efectivo(totales, rng):
    """Exacto, redondeo al euro, a 5 € o al billete inmediatamente superior."""
    salida = []
    for total, e in zip(totales, rng.choice(4, size=len(totales), p=[0.3, 0.3, 0.25, 0.15]).tolist()):
        if e == 0:
            salida.append(total)
        elif e in (1, 2):
            paso = 100 if e == 1 else 500
            salida.append(-(-total // paso) * paso)
        else:
            billete = next((b for b in (1000, 2000, 5000, 10000, 20000) if b >= total), None)
            salida.append(billete or -(-total // 5000) * 5000)
    return salida


# ------------------------------------------------------------------ validación de bloque
def validar_bloque(plantilla, columnas, n):
    for nombre, campo in plantilla.campos.items():
        valores = columnas[nombre]
        if len(valores) != n:
            raise ErrorValidacion(f"{nombre}: {len(valores)} valores para {n} filas")
        t = campo.tipo
        if t == "entero":
            arr = np.asarray(valores)
            if n and (arr.min() < campo.min or arr.max() > campo.max):
                raise ErrorValidacion(f"{nombre}: valor fuera de [{campo.min}, {campo.max}]")
        if t == "fecha":
            arr = np.asarray(valores, dtype="datetime64[D]")
            if n and (arr.min() < np.datetime64(campo.desde) or arr.max() > np.datetime64(campo.hasta)):
                raise ErrorValidacion(f"{nombre}: fecha fuera de rango")
        if t == "dias_despues":
            diferencia = np.asarray(valores, dtype="datetime64[D]") - np.asarray(columnas[campo.base], dtype="datetime64[D]")
            if n and not np.all(diferencia == np.timedelta64(campo.dias, "D")):
                raise ErrorValidacion(f"{nombre}: relación con {campo.base} incoherente")
        if t == "meses_despues" and any(f < b for f, b in zip(valores, columnas[campo.base])):
            raise ErrorValidacion(f"{nombre}: termina antes de {campo.base}")
        if t in {"producto", "suma", "resta", "porcentaje", "total_lineas", "efectivo", "cambio", "entero"}:
            if any(abs(v) >= SEGURO_JSON for v in valores):
                raise ErrorValidacion(f"{nombre}: desbordamiento (|valor| ≥ 2^53)")
        if t == "cambio" and any(v < 0 for v in valores):
            raise ErrorValidacion(f"{nombre}: cambio negativo")
        if t == "lineas" and not all(valores):
            raise ErrorValidacion(f"{nombre}: documento sin líneas")
    # Reglas de negocio declaradas en la plantilla (expresiones de pandas sobre la fila).
    if plantilla.reglas:
        import pandas as pd
        tabla = pd.DataFrame({k: columnas[k] for k in plantilla.escalares})
        for regla in plantilla.reglas:
            cumple = tabla.eval(regla)
            if not bool(cumple.all()):
                primera = int((~cumple).to_numpy().argmax())
                raise ErrorValidacion(f"Regla incumplida «{regla}» en la fila {primera + 1} del bloque")
    # Coherencia contable: la suma de líneas cuadra con los totales almacenados.
    for nombre, campo in plantilla.campos.items():
        if campo.tipo == "total_lineas" and campo.concepto in {"base", "total"}:
            for lineas, v, tot in zip(columnas[campo.lineas], columnas[nombre], _totales_bloque(plantilla, columnas, campo)):
                if campo.concepto == "base" and sum(l["base_centimos"] for l in lineas) != v:
                    raise ErrorValidacion(f"{nombre}: la suma de líneas no cuadra")
                if campo.concepto == "total" and v != tot:
                    raise ErrorValidacion(f"{nombre}: total incoherente")


def _totales_bloque(plantilla, columnas, campo):
    """Recalcula base + IVA − retención a partir del desglose almacenado."""
    for lineas in columnas[campo.lineas]:
        bases, cuotas = {}, {}
        for l in lineas:
            bases[l["iva_pct"]] = bases.get(l["iva_pct"], 0) + l["base_centimos"]
            if "cuota_centimos" in l:
                cuotas[l["iva_pct"]] = cuotas.get(l["iva_pct"], 0) + l["cuota_centimos"]
        modo = plantilla.calculo.modo
        if plantilla.calculo.redondeo == "base_agrupada":
            cuotas = {t: contabilidad.redondear_centimos(b * t, 100, modo) for t, b in bases.items()}
        base = sum(bases.values())
        ret = contabilidad.redondear_centimos(base * plantilla.calculo.retencion_pct, 100, modo)
        yield base + sum(cuotas.values()) - ret


# ------------------------------------------------------------------ API
def generar_particion(plantilla, semilla, particion, n=None):
    """Genera las ``n`` primeras filas de la partición lógica ``particion``."""
    n = TAMANO_PARTICION if n is None else n
    if not 0 <= n <= TAMANO_PARTICION:
        raise ValueError("n fuera de la partición")
    ctx = Contexto(plantilla, semilla, particion, n)
    for nombre, campo in plantilla.campos.items():
        ctx.columnas[nombre] = _columna(nombre, campo, clave_campo(plantilla, nombre), ctx)
    validar_bloque(plantilla, ctx.columnas, n)
    nombres = list(plantilla.campos)
    return [dict(zip(nombres, valores)) for valores in zip(*(ctx.columnas[c] for c in nombres))]


def num_particiones(cantidad):
    return -(-cantidad // TAMANO_PARTICION)


def filas_en_particion(cantidad, particion):
    return min(TAMANO_PARTICION, cantidad - particion * TAMANO_PARTICION)


def filas(plantilla, cantidad, semilla):
    for p in range(num_particiones(cantidad)):
        yield from generar_particion(plantilla, semilla, p, filas_en_particion(cantidad, p))


def versiones():
    import babel
    return {"python": platform.python_version(), "implementacion": sys.implementation.name,
            "numpy": np.__version__, "faker": faker_pkg.VERSION, "babel": babel.__version__,
            "sistema": platform.platform()}


def manifiesto(plantilla, cantidad, semilla, **extra):
    """Todo lo necesario para reproducir un lote."""
    return {
        "plantilla": plantilla.clave, "version_plantilla": plantilla.version,
        "huella_plantilla": plantilla.huella, "esquema": plantilla.model_dump(mode="json"),
        "cantidad": cantidad, "semilla_maestra": semilla,
        "particiones": {"tamano": TAMANO_PARTICION, "numero": num_particiones(cantidad),
                        "derivacion": "SeedSequence(semilla, spawn_key=(particion, crc32(plantilla.campo), sub))",
                        "generador": "numpy.random.PCG64", "faker": "Faker('es_ES') por partición y campo"},
        "localizacion": "es_ES", "catalogo_direcciones": "PROVINCIAS (INE) · motor.py",
        "versiones": versiones(), **extra,
    }
