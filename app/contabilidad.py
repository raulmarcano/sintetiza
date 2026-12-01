"""Cálculo monetario en céntimos enteros, formato con Babel y lectura de vuelta.

El cálculo y el formato son decisiones distintas: los registros guardan enteros en
céntimos; Babel aplica el patrón de la plantilla al documento; la lectura de vuelta
normaliza el texto al mismo entero.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

from babel.dates import format_date
from babel.numbers import format_currency, parse_decimal
from num2words import num2words

LOCALE = "es_ES"
MODOS = {"ROUND_HALF_UP": ROUND_HALF_UP, "ROUND_HALF_EVEN": ROUND_HALF_EVEN}


def redondear_centimos(numerador: int, denominador: int, modo="ROUND_HALF_UP") -> int:
    """Redondea numerador/denominador (céntimos) a un entero de céntimos."""
    return int((Decimal(numerador) / Decimal(denominador)).quantize(Decimal(1), rounding=MODOS[modo]))


def calcular_lineas(lineas, perfil):
    """Completa cada línea y devuelve los totales de la factura.

    Orden: importe bruto → descuento de línea → base → IVA. Con ``por_linea`` se
    redondea la cuota de cada línea; con ``base_agrupada`` se redondea la cuota de
    la base acumulada por tipo.
    """
    modo = perfil.modo
    bases_por_tipo, cuotas_por_tipo = {}, {}
    bruto_total = descuento_total = 0
    for linea in lineas:
        bruto = linea["cantidad"] * linea["precio_centimos"]
        descuento = redondear_centimos(bruto * linea["descuento_pct"], 100, modo)
        base = bruto - descuento
        linea["bruto_centimos"] = bruto
        linea["descuento_centimos"] = descuento
        linea["base_centimos"] = base
        tipo = linea["iva_pct"]
        bases_por_tipo[tipo] = bases_por_tipo.get(tipo, 0) + base
        if perfil.redondeo == "por_linea":
            cuota = redondear_centimos(base * tipo, 100, modo)
            linea["cuota_centimos"] = cuota
            cuotas_por_tipo[tipo] = cuotas_por_tipo.get(tipo, 0) + cuota
        bruto_total += bruto
        descuento_total += descuento
    if perfil.redondeo == "base_agrupada":
        cuotas_por_tipo = {t: redondear_centimos(b * t, 100, modo) for t, b in bases_por_tipo.items()}
    desglose = [{"iva_pct": t, "base_centimos": bases_por_tipo[t], "cuota_centimos": cuotas_por_tipo[t]}
                for t in sorted(bases_por_tipo, reverse=True)]
    base_total = sum(bases_por_tipo.values())
    iva_total = sum(cuotas_por_tipo.values())
    retencion = redondear_centimos(base_total * perfil.retencion_pct, 100, modo)
    return {
        "bruto": bruto_total, "descuento": descuento_total, "base": base_total,
        "iva": iva_total, "retencion": retencion, "total": base_total + iva_total - retencion,
        "desglose": desglose,
    }


# ------------------------------------------------------------------ formato
def euros(centimos, patron=None) -> str:
    """72,42 € · con el patrón de la plantilla si se indica (sintaxis CLDR)."""
    return format_currency(Decimal(centimos).scaleb(-2), "EUR", format=patron, locale=LOCALE)


_LIMPIAR = re.compile(r"[\s  €]|EUR", re.IGNORECASE)


def leer_importe(texto: str) -> int:
    """Lectura de vuelta: «1.234,56 €», «−72,42» → céntimos enteros."""
    limpio = _LIMPIAR.sub("", texto).replace("−", "-")
    if not re.fullmatch(r"-?[\d.]+(,\d{1,2})?", limpio):
        raise ValueError(f"No es un importe: {texto!r}")
    valor = parse_decimal(limpio, locale=LOCALE, strict=False)
    return int((valor * 100).quantize(Decimal(1)))


def fecha_larga(iso: str) -> str:
    return format_date(_fecha(iso), format="d 'de' MMMM 'de' y", locale=LOCALE)


def fecha_corta(iso: str) -> str:
    return format_date(_fecha(iso), format="dd/MM/yyyy", locale=LOCALE)


def _fecha(iso):
    from datetime import date
    return date.fromisoformat(iso)


# ------------------------------------------------------------------ cantidades en letras
_APOCOPE = re.compile(r"\b(veinti)?uno(?= (mil|millón|millones|billón|billones)\b)")


def entero_en_letras(n: int, apocope_final=False) -> str:
    """num2words + reglas de español: «veintiún mil», «doscientos un mil»."""
    texto = num2words(n, lang="es")
    texto = _APOCOPE.sub(lambda m: "veintiún" if m.group(1) else "un", texto)
    if apocope_final:  # delante de sustantivo masculino: «veintiún euros», «un euro»
        texto = re.sub(r"veintiuno$", "veintiún", texto)
        texto = re.sub(r"\buno$", "un", texto)
    return texto


def importe_en_letras(centimos: int) -> str:
    if centimos < 0:
        return "menos " + importe_en_letras(-centimos)
    euros_, cent = divmod(centimos, 100)
    texto = entero_en_letras(euros_, apocope_final=True)
    # «un millón de euros»: de ante sustantivo cuando la cifra acaba en millón/es.
    de = " de" if re.search(r"(millón|millones)$", texto) else ""
    texto += de + (" euro" if euros_ == 1 else " euros")
    if cent:
        texto += " con " + entero_en_letras(cent, apocope_final=True) + (" céntimo" if cent == 1 else " céntimos")
    return texto
