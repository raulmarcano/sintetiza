"""Mide rendimiento y espacio en el equipo local (hito 6) y escribe evidencias/escala.json.

    python herramientas/medir.py [--millon] [--trabajadores 4]

Mide 10.000 filas siempre y 1.000.000 con --millon. Incluye una interrupción simulada y
su reanudación. La extrapolación a 100 M es una estimación: tamaño medio por fila
medido × filas, y tiempo con el mismo número de trabajadores.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


def medir(plantilla, cantidad, formato, trabajadores, interrumpir=False):
    from app import trabajos
    t = trabajos.crear(plantilla, cantidad, 42, formato, trabajadores)
    inicio = time.perf_counter()
    reanudacion = None
    if interrumpir:
        trabajos.ejecutar(t, trabajadores, fallar_tras=max(1, trabajos.estado(t)["unidades"]["total"] // 2))
        r0 = time.perf_counter()
        trabajos.ejecutar(t, trabajadores)
        reanudacion = round(time.perf_counter() - r0, 2)
    else:
        trabajos.ejecutar(t, trabajadores)
    pared = time.perf_counter() - inicio
    e = trabajos.estado(t)
    assert e["filas"] == cantidad, (e["filas"], cantidad)
    return {"plantilla": plantilla, "formato": formato, "filas": cantidad, "trabajadores": trabajadores,
            "segundos": round(pared, 2), "filas_por_segundo": round(cantidad / pared),
            "bytes": e["bytes"], "bytes_por_fila": round(e["bytes"] / cantidad, 1),
            "rss_max_mb_por_trabajador": e["metricas"]["rss_max_mb"], "cpu_segundos": e["metricas"]["cpu_segundos"],
            "reanudacion_segundos": reanudacion, "reanudaciones": e["reanudaciones"],
            "estimacion_100M": {"gb": round(e["bytes"] / cantidad * 1e8 / 1e9, 1),
                                "horas": round(1e8 / (cantidad / pared) / 3600, 2)}}


def principal():
    ap = argparse.ArgumentParser()
    ap.add_argument("--millon", action="store_true")
    ap.add_argument("--trabajadores", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    a = ap.parse_args()
    temporal = Path(tempfile.mkdtemp(prefix="AXActitud-medida-"))
    os.environ["AXActitud_DATOS"] = str(temporal)
    import psutil
    resultados = {"equipo": {"cpu": platform.processor(), "nucleos": os.cpu_count(),
                             "ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "sistema": platform.platform(),
                             "python": platform.python_version()}, "medidas": []}
    casos = [("clientes", 10_000, "csv", 1, False), ("facturas", 10_000, "csv", 1, False),
             ("facturas", 10_000, "sql", 1, False), ("facturas", 200, "pdf", 1, False)]
    if a.millon:
        casos += [("clientes", 1_000_000, "csv", a.trabajadores, True),
                  ("facturas", 1_000_000, "jsonl", a.trabajadores, False)]
    for caso in casos:
        print("Midiendo", caso[:4], "…", flush=True)
        r = medir(*caso)
        resultados["medidas"].append(r)
        print("  ", {k: r[k] for k in ("segundos", "filas_por_segundo", "bytes_por_fila", "reanudacion_segundos")},
              "· 100M ≈", r["estimacion_100M"], flush=True)
    destino = RAIZ / "evidencias"
    destino.mkdir(exist_ok=True)
    (destino / "escala.json").write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(temporal, ignore_errors=True)
    print("Escrito", destino / "escala.json")


if __name__ == "__main__":
    principal()
