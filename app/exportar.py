"""Representación de los registros en CSV, JSON, JSON Lines, SQL (SQLite) y HTML.

Todos los formatos se escriben a partir del mismo registro tipado. Los importes se
emiten como enteros en céntimos y las fechas en ISO 8601. Las listas anidadas
(líneas, desglose de IVA) se exportan como tablas hijas con clave externa.
"""
from __future__ import annotations

import csv
import io
import json

ENTEROS = {"entero", "producto", "suma", "resta", "porcentaje", "total_lineas", "efectivo", "cambio"}
COLUMNAS_LINEA = [("orden", "INTEGER"), ("concepto", "TEXT"), ("cantidad", "INTEGER"),
                  ("precio_centimos", "INTEGER"), ("descuento_pct", "INTEGER"), ("iva_pct", "INTEGER"),
                  ("bruto_centimos", "INTEGER"), ("descuento_centimos", "INTEGER"),
                  ("base_centimos", "INTEGER"), ("cuota_centimos", "INTEGER")]
COLUMNAS_DESGLOSE = [("iva_pct", "INTEGER"), ("base_centimos", "INTEGER"), ("cuota_centimos", "INTEGER")]


def _tipo_valores(valores):
    if all(isinstance(v, int) for v in valores):
        return "INTEGER"
    if all(isinstance(v, str) for v in valores):
        return "TEXT"
    return "BLOB"  # afinidad neutra para listas con tipos mixtos


def tipo_sql(campo):
    if campo.tipo in ENTEROS:
        return "INTEGER"
    if campo.tipo == "opcion":
        return _tipo_valores(campo.valores)
    if campo.tipo == "constante":
        return _tipo_valores([campo.valor])
    if campo.tipo == "mapa":
        return _tipo_valores(list(campo.valores.values()))
    return "TEXT"


def clave_primaria(plantilla):
    nombre, campo = next(iter(plantilla.campos.items()))
    return nombre if campo.tipo == "secuencia" else None


def columnas_lista(plantilla, nombre):
    campo = plantilla.campos[nombre]
    if campo.tipo == "desglose_iva":
        return COLUMNAS_DESGLOSE
    if plantilla.calculo.redondeo == "base_agrupada":
        return [c for c in COLUMNAS_LINEA if c[0] != "cuota_centimos"]
    return COLUMNAS_LINEA


def tabla_hija(plantilla, nombre):
    return f"{plantilla.clave}_{nombre}"


def formatos(plantilla):
    salida = {"csv": "CSV", "json": "JSON", "jsonl": "JSON Lines", "sql": "SQL · SQLite"}
    for nombre, campo in plantilla.listas.items():
        salida[f"csv-{nombre}"] = f"CSV · {campo.etiqueta}"
    if plantilla.documento:
        salida["html"] = "HTML imprimible"
    if plantilla.pdf:
        salida["pdf"] = "PDF (ZIP)"
    return salida


TIPOS_MIME = {"csv": "text/csv", "json": "application/json", "jsonl": "application/x-ndjson",
              "sql": "application/sql", "html": "text/html", "pdf": "application/zip"}


def mime(formato):
    return TIPOS_MIME["csv" if formato.startswith("csv-") else formato]


def extension(formato):
    return "csv" if formato.startswith("csv-") else ("zip" if formato == "pdf" else formato)


def literal_sql(valor):
    if valor is None:
        return "NULL"
    if isinstance(valor, bool):
        return "1" if valor else "0"
    if isinstance(valor, (int, float)):
        return str(valor)
    return "'" + str(valor).replace("'", "''") + "'"


def esquema_sql(plantilla):
    pk = clave_primaria(plantilla)
    definiciones = []
    for nombre, campo in plantilla.escalares.items():
        extra = " PRIMARY KEY" if nombre == pk else ""
        definiciones.append(f'"{nombre}" {tipo_sql(campo)}{extra}')
    sentencias = [f'CREATE TABLE "{plantilla.clave}" ({", ".join(definiciones)});']
    for nombre in plantilla.listas:
        cols = ", ".join(f'"{c}" {t}' for c, t in columnas_lista(plantilla, nombre))
        ref = f' REFERENCES "{plantilla.clave}"("{pk}")' if pk else ""
        sentencias.append(f'CREATE TABLE "{tabla_hija(plantilla, nombre)}" '
                          f'("{plantilla.clave}_{pk or "rowid"}" TEXT NOT NULL{ref}, {cols});')
    return "\n".join(sentencias) + "\n"


class Exportador:
    """Escritor incremental: ``inicio()``, ``bloque(filas)`` y ``fin()`` devuelven texto."""

    def __init__(self, plantilla, formato, documentos=None, completo=True):
        self.plantilla, self.formato, self.completo = plantilla, formato, completo
        self.documentos = documentos  # (plantilla Jinja de cabecera, de cuerpo)
        self.primera = True
        self._buf = io.StringIO(newline="")
        self.pk = clave_primaria(plantilla)
        if formato == "csv":
            self.cols = list(plantilla.escalares)
            self._csv = csv.writer(self._buf)
        elif formato.startswith("csv-"):
            self.lista = formato[4:]
            if self.lista not in plantilla.listas:
                raise ValueError("Lista desconocida")
            self.cols = [c for c, _ in columnas_lista(plantilla, self.lista)]
            self._csv = csv.writer(self._buf)
        elif formato not in {"json", "jsonl", "sql", "html"}:
            raise ValueError(f"Formato no disponible: {formato}")

    def _vaciar(self):
        texto = self._buf.getvalue()
        self._buf.seek(0)
        self._buf.truncate(0)
        return texto

    def inicio(self):
        f = self.formato
        if f == "csv":
            self._csv.writerow(self.cols)
        elif f.startswith("csv-"):
            self._csv.writerow([f"{self.plantilla.clave}_{self.pk or 'rowid'}", *self.cols])
        elif f == "json" and self.completo:
            self._buf.write("[")
        elif f == "sql":
            if self.completo:
                self._buf.write("PRAGMA foreign_keys = ON;\nBEGIN;\n" + esquema_sql(self.plantilla))
            else:
                self._buf.write("BEGIN;\n")
        elif f == "html" and self.completo:
            self._buf.write(self.documentos[0].render(titulo=self.plantilla.nombre))
        return self._vaciar()

    def bloque(self, filas):
        f, p, buf = self.formato, self.plantilla, self._buf
        for fila in filas:
            if f == "csv":
                self._csv.writerow([fila[c] for c in self.cols])
            elif f.startswith("csv-"):
                padre = fila[self.pk] if self.pk else ""
                for elem in fila[self.lista]:
                    self._csv.writerow([padre, *(elem.get(c) for c in self.cols)])
            elif f == "json":
                if not self.primera:
                    buf.write(",\n")
                buf.write(json.dumps(fila, ensure_ascii=False))
            elif f == "jsonl":
                buf.write(json.dumps(fila, ensure_ascii=False) + "\n")
            elif f == "sql":
                cols = ", ".join(f'"{c}"' for c in p.escalares)
                valores = ", ".join(literal_sql(fila[c]) for c in p.escalares)
                buf.write(f'INSERT INTO "{p.clave}" ({cols}) VALUES ({valores});\n')
                for nombre in p.listas:
                    hijas = columnas_lista(p, nombre)
                    nombres = ", ".join(f'"{c}"' for c in [f"{p.clave}_{self.pk or 'rowid'}", *(c for c, _ in hijas)])
                    for elem in fila[nombre]:
                        vals = ", ".join(literal_sql(v) for v in [fila[self.pk] if self.pk else None,
                                                                  *(elem.get(c) for c, _ in hijas)])
                        buf.write(f'INSERT INTO "{tabla_hija(p, nombre)}" ({nombres}) VALUES ({vals});\n')
            elif f == "html":
                buf.write(self.documentos[1].render(r=fila, plantilla=p))
            self.primera = False
        return self._vaciar()

    def fin(self):
        f = self.formato
        if f == "json" and self.completo:
            return "]\n"
        if f == "sql":
            return "COMMIT;\n"
        if f == "html" and self.completo:
            return "</body></html>\n"
        return ""
