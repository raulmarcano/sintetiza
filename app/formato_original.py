"""Leer un valor tal como aparece en un documento y escribir otro con la misma forma.

* Importes: «72,42 €», «USD$ 25.23», «$3.78», «1.234,56»: se conservan prefijo, sufijo,
  separador decimal y de miles.
* Fechas, también dentro de un texto: «Fri 04/07/2017 11:36 AM» → se sustituye la fecha
  con el mismo orden y separador y se recalcula el día de la semana.
* Texto con patrón: «9hqjxvufdr», «#e6d598ef»: letra por letra, cifra por cifra.
"""
from __future__ import annotations

import re
from datetime import date

NUM = r"-?(?:\d{1,3}(?:[.,\s]\d{3})+|\d+)[.,]\d{2}"
IMPORTE = re.compile(rf"^(?P<pre>[^\d\-]*?)(?P<num>{NUM})(?P<suf>\s?(?:€|EUR|\$|USD)?)$")
FECHA = re.compile(r"(?P<a>\d{1,4})(?P<sep>[/.\-])(?P<b>\d{1,2})(?P=sep)(?P<c>\d{2,4})")
DIAS = {"en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "es": ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]}


# ------------------------------------------------------------------ importes
def partes_importe(texto):
    m = IMPORTE.match(texto.strip())
    if not m or not (m.group("pre").strip() in {"", "$", "€", "USD", "USD$", "US$", "EUR", "£"} or len(m.group("pre")) <= 5):
        return None
    num = m.group("num")
    decimal = num[-3]
    miles = next((c for c in num[:-3] if not c.isdigit() and c != "-"), "")
    cifras = re.sub(r"\D", "", num)
    valor = int(cifras) * (-1 if num.startswith("-") else 1)
    return {"pre": m.group("pre"), "suf": m.group("suf"), "decimal": decimal, "miles": miles, "centimos": valor}


def escribir_importe(centimos, partes):
    entero, frac = divmod(abs(centimos), 100)
    texto = f"{entero:,}".replace(",", partes["miles"] or "") if partes["miles"] else str(entero)
    signo = "-" if centimos < 0 else ""
    return f"{partes['pre']}{signo}{texto}{partes['decimal']}{frac:02d}{partes['suf']}"


# ------------------------------------------------------------------ fechas
def partes_fecha(texto):
    """Localiza una fecha (también dentro de un texto). Devuelve su forma o None."""
    m = FECHA.search(texto)
    if not m:
        return None
    a, b, c = m.group("a"), m.group("b"), m.group("c")
    if len(a) == 4:
        orden, (y, mes, d) = "ymd", (int(a), int(b), int(c))
    else:
        x, z = int(a), int(b)
        orden = "mdy" if z > 12 >= x else "dmy"  # ambiguo → día/mes (convención española)
        d, mes = (z, x) if orden == "mdy" else (x, z)
        y = int(c) + (2000 if len(c) == 2 else 0)
    try:
        valor = date(y, mes, d)
    except ValueError:
        return None
    dia = None
    for idioma, nombres in DIAS.items():
        for n in nombres:
            if re.search(rf"\b{re.escape(n)}\b", texto, re.IGNORECASE):
                dia = idioma
    return {"inicio": m.start(), "fin": m.end(), "orden": orden, "sep": m.group("sep"),
            "anchos": [len(a), len(b), len(c)], "valor": valor, "dia": dia}


def escribir_fecha(iso, original):
    p = partes_fecha(original)
    if p is None:
        return iso
    f = date.fromisoformat(iso)
    trozos = {"ymd": (f.year, f.month, f.day), "dmy": (f.day, f.month, f.year), "mdy": (f.month, f.day, f.year)}[p["orden"]]
    texto = p["sep"].join(str(v % 100 if ancho == 2 and v > 99 else v).zfill(ancho)
                          for v, ancho in zip(trozos, p["anchos"]))
    salida = original[:p["inicio"]] + texto + original[p["fin"]:]
    if p["dia"]:
        nuevo = DIAS[p["dia"]][f.weekday()]
        for n in DIAS[p["dia"]]:
            salida = re.sub(rf"\b{re.escape(n)}\b", lambda m: nuevo.upper() if m.group(0).isupper() else nuevo,
                            salida, flags=re.IGNORECASE)
    return salida


# ------------------------------------------------------------------ texto con patrón
MINUSCULAS, MAYUSCULAS, CIFRAS = "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "0123456789"


_LEXICO = None


def _lexico():
    """Palabras reales agrupadas por longitud (vocabulario de Faker es_ES)."""
    global _LEXICO
    if _LEXICO is None:
        from faker import Faker
        palabras = sorted({w for w in Faker("es_ES").get_words_list() if w.isalpha() and len(w) >= 2})
        _LEXICO = {}
        for w in palabras:
            _LEXICO.setdefault(len(w), []).append(w)
    return _LEXICO


def _palabra(original, rng):
    lexico = _lexico()
    for delta in (0, 1, -1, 2, -2, 3):
        candidatas = lexico.get(len(original) + delta)
        if candidatas:
            w = candidatas[rng.integers(len(candidatas))]
            if original.isupper():
                return w.upper()
            return w.capitalize() if original[0].isupper() else w
    return original


def con_patron(original, rng):
    """Misma forma que el original. Las palabras (solo letras) se cambian por palabras
    reales de longitud parecida y misma caja; en los códigos, letra↔letra y cifra↔cifra
    (en hexadecimal, dentro de a-f). Puntuación y espacios se conservan."""
    if not any(c.isdigit() for c in original):
        return re.sub(r"[^\W\d_]{2,}", lambda m: _palabra(m.group(0), rng), original)
    return _codigo(original, rng)


def _codigo(original, rng):
    hexadecimal = bool(re.fullmatch(r"[#]?[0-9a-fA-F]+", original)) and any(c.isdigit() for c in original)
    salida = []
    for c in original:
        if c.isdigit():
            salida.append(CIFRAS[rng.integers(10)])
        elif c.isalpha() and c.isascii():
            alfabeto = MINUSCULAS[:6] if hexadecimal else MINUSCULAS
            letra = alfabeto[rng.integers(len(alfabeto))]
            salida.append(letra.upper() if c.isupper() else letra)
        else:
            salida.append(c)
    return "".join(salida)
