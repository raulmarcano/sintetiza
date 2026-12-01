"""Trabajos locales en segundo plano con reanudación.

* El estado vive en SQLite (``datos/trabajos.sqlite``).
* La unidad de trabajo es (partición lógica, tramo). Cada unidad se escribe en un
  archivo temporal, se sincroniza, se renombra y se registra con recuento y sha256.
* Al reanudar se omiten las unidades publicadas cuyo archivo conserva su checksum;
  el resto se regenera. Como la generación es determinista por partición, un
  reintento o un cambio en el número de trabajadores produce los mismos bytes.

Uso desde la línea de órdenes::

    python -m app.trabajos crear facturas 1000000 42 csv
    python -m app.trabajos ejecutar <id> --trabajadores 4
    python -m app.trabajos estado <id>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
import zipfile
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import psutil

from . import exportar, motor

RAIZ_PROYECTO = motor.RAIZ.parent
DOCS_POR_TRAMO = 250


def directorio_datos():
    return Path(os.environ.get("AXActitud_DATOS", RAIZ_PROYECTO / "datos"))


def _bd():
    ruta = directorio_datos() / "trabajos.sqlite"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ruta, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS trabajos (
            id TEXT PRIMARY KEY, creado TEXT, plantilla TEXT, huella TEXT, cantidad INTEGER,
            semilla INTEGER, formato TEXT, estado TEXT, trabajadores INTEGER, pid INTEGER,
            mensaje TEXT, iniciado REAL, terminado REAL, segundos_activos REAL DEFAULT 0,
            reanudaciones INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS unidades (
            trabajo TEXT, particion INTEGER, tramo INTEGER, filas INTEGER, bytes INTEGER,
            sha256 TEXT, archivo TEXT, segundos REAL, rss_max INTEGER, cpu REAL,
            PRIMARY KEY (trabajo, particion, tramo));
        CREATE TABLE IF NOT EXISTS incidencias (
            trabajo TEXT, particion INTEGER, tramo INTEGER, registro TEXT, detalle TEXT);
    """)
    return con


def carpeta(trabajo_id):
    return directorio_datos() / "trabajos" / trabajo_id


# ------------------------------------------------------------------ planificación
def unidades(cantidad, formato):
    """Lista estable de (partición, tramo, desde, hasta) con índices locales a la partición."""
    salida = []
    for p in range(motor.num_particiones(cantidad)):
        n = motor.filas_en_particion(cantidad, p)
        paso = DOCS_POR_TRAMO if formato == "pdf" else n
        for t, desde in enumerate(range(0, n, paso)):
            salida.append((p, t, desde, min(n, desde + paso)))
    return salida


def nombre_archivo(formato, p, t):
    ext = exportar.extension(formato) if formato != "json" else "jsonl"
    return f"parte-{p:06d}-{t:03d}.{ext}"


def crear(plantilla_clave, cantidad, semilla, formato, trabajadores=1, catalogo=None):
    catalogo = catalogo or motor.cargar()
    plantilla = catalogo[plantilla_clave]
    if formato not in exportar.formatos(plantilla) or formato in {"json", "html"}:
        raise ValueError("Formato no disponible para trabajos (usa csv, jsonl, sql o pdf)")
    trabajo_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    destino = carpeta(trabajo_id)
    destino.mkdir(parents=True)
    extra = {"formato": formato, "unidades": len(unidades(cantidad, formato)),
             "creado": datetime.now(timezone.utc).isoformat()}
    if formato == "pdf":
        from . import render_pdf
        extra["fuentes"] = render_pdf.fuentes_manifiesto()
        extra["presentacion"] = plantilla.pdf.model_dump() if plantilla.pdf else None
    manifiesto = motor.manifiesto(plantilla, cantidad, semilla, **extra)
    (destino / "manifiesto.json").write_text(json.dumps(manifiesto, ensure_ascii=False, indent=2), encoding="utf-8")
    if formato == "sql":
        (destino / "000-esquema.sql").write_text(exportar.esquema_sql(plantilla), encoding="utf-8")
    with closing(_bd()) as con:
        con.execute("INSERT INTO trabajos (id, creado, plantilla, huella, cantidad, semilla, formato, estado,"
                    " trabajadores) VALUES (?,?,?,?,?,?,?,?,?)",
                    (trabajo_id, extra["creado"], plantilla_clave, plantilla.huella, cantidad, semilla,
                     formato, "pendiente", trabajadores))
    return trabajo_id


def lanzar(trabajo_id, trabajadores=None):
    """Arranca un proceso local independiente del servidor web."""
    args = [sys.executable, "-m", "app.trabajos", "ejecutar", trabajo_id]
    if trabajadores:
        args += ["--trabajadores", str(trabajadores)]
    banderas = 0
    if os.name == "nt":
        banderas = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    log = open(carpeta(trabajo_id) / "proceso.log", "ab")
    return subprocess.Popen(args, cwd=RAIZ_PROYECTO, stdout=log, stderr=log, creationflags=banderas,
                            env={**os.environ, "AXActitud_DATOS": str(directorio_datos())})


# ------------------------------------------------------------------ ejecución
def _sha256(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


_CATALOGO = None


def _plantilla(clave, huella):
    global _CATALOGO
    if _CATALOGO is None:
        _CATALOGO = motor.cargar()
    plantilla = _CATALOGO[clave]
    if plantilla.huella != huella:
        raise RuntimeError("La plantilla cambió desde que se creó el trabajo: crea un trabajo nuevo")
    return plantilla


def _trabajar(args):
    """Se ejecuta en un proceso trabajador. Devuelve los datos de publicación."""
    clave, huella, semilla, formato, cantidad, destino, p, t, desde, hasta = args
    inicio, cpu0 = time.perf_counter(), psutil.Process().cpu_times()
    plantilla = _plantilla(clave, huella)
    filas = motor.generar_particion(plantilla, semilla, p, motor.filas_en_particion(cantidad, p))[desde:hasta]
    final = Path(destino) / nombre_archivo(formato, p, t)
    temporal = final.with_name("." + final.name + ".tmp")
    incidencias = []
    if formato == "pdf":
        incidencias = _escribir_pdfs(plantilla, filas, temporal)
    else:
        exp = exportar.Exportador(plantilla, "jsonl" if formato == "json" else formato, completo=False)
        with open(temporal, "w", encoding="utf-8", newline="") as f:
            f.write(exp.inicio())
            for i in range(0, len(filas), 1024):
                f.write(exp.bloque(filas[i:i + 1024]))
            f.write(exp.fin())
            f.flush()
            os.fsync(f.fileno())
    sha = _sha256(temporal)
    os.replace(temporal, final)
    cpu1 = psutil.Process().cpu_times()
    memoria = psutil.Process().memory_info()
    rss = getattr(memoria, "peak_wset", None) or memoria.rss
    return {"particion": p, "tramo": t, "filas": len(filas), "bytes": final.stat().st_size, "sha256": sha,
            "archivo": final.name, "segundos": time.perf_counter() - inicio, "rss_max": rss,
            "cpu": (cpu1.user - cpu0.user) + (cpu1.system - cpu0.system), "incidencias": incidencias}


def _escribir_pdfs(plantilla, filas, temporal):
    from . import documentos
    incidencias = []
    with zipfile.ZipFile(temporal, "w", compression=zipfile.ZIP_STORED) as z:
        for r in filas:
            datos, fallos = documentos.pdf_verificado(plantilla, r)
            clave = next(iter(r.values()))
            incidencias.extend({"registro": clave, "detalle": f} for f in fallos)
            info = zipfile.ZipInfo(f"{clave}.pdf", date_time=(2025, 1, 1, 0, 0, 0))
            z.writestr(info, datos)
    with open(temporal, "rb+") as f:
        os.fsync(f.fileno())
    return incidencias


def ejecutar(trabajo_id, trabajadores=None, fallar_tras=None):
    """Ejecuta o reanuda un trabajo. ``fallar_tras`` simula una interrupción (pruebas)."""
    with closing(_bd()) as con:
        fila = con.execute("SELECT * FROM trabajos WHERE id=?", (trabajo_id,)).fetchone()
        if fila is None:
            raise KeyError(trabajo_id)
        trabajadores = trabajadores or fila["trabajadores"] or 1
        destino = carpeta(trabajo_id)
        for tmp in destino.glob(".*.tmp"):
            tmp.unlink()  # restos de una unidad sin publicar
        publicadas = {}
        for u in con.execute("SELECT * FROM unidades WHERE trabajo=?", (trabajo_id,)):
            ruta = destino / u["archivo"]
            if ruta.exists() and ruta.stat().st_size == u["bytes"] and _sha256(ruta) == u["sha256"]:
                publicadas[(u["particion"], u["tramo"])] = u
            else:
                con.execute("DELETE FROM unidades WHERE trabajo=? AND particion=? AND tramo=?",
                            (trabajo_id, u["particion"], u["tramo"]))
        pendientes = [u for u in unidades(fila["cantidad"], fila["formato"]) if (u[0], u[1]) not in publicadas]
        reanudacion = 1 if publicadas or fila["estado"] not in {"pendiente"} else 0
        con.execute("UPDATE trabajos SET estado='en_curso', pid=?, trabajadores=?, iniciado=COALESCE(iniciado, ?),"
                    " reanudaciones=reanudaciones+?, mensaje=NULL WHERE id=?",
                    (os.getpid(), trabajadores, time.time(), reanudacion, trabajo_id))
        args = [(fila["plantilla"], fila["huella"], fila["semilla"], fila["formato"], fila["cantidad"],
                 str(destino), *u) for u in pendientes]
        t0 = time.perf_counter()
        hechas = 0
        try:
            if trabajadores == 1:
                for a in args:
                    _publicar(con, trabajo_id, _trabajar(a))
                    hechas += 1
                    if fallar_tras is not None and hechas >= fallar_tras:
                        raise KeyboardInterrupt("interrupción simulada")
            else:
                with ProcessPoolExecutor(max_workers=trabajadores) as pool:
                    en_vuelo, cola = set(), iter(args)
                    for a in cola:
                        en_vuelo.add(pool.submit(_trabajar, a))
                        if len(en_vuelo) >= trabajadores * 2:
                            break
                    while en_vuelo:
                        listas, en_vuelo = wait(en_vuelo, return_when=FIRST_COMPLETED)
                        for fut in listas:
                            _publicar(con, trabajo_id, fut.result())
                            hechas += 1
                            siguiente = next(cola, None)
                            if siguiente is not None:
                                en_vuelo.add(pool.submit(_trabajar, siguiente))
                        if fallar_tras is not None and hechas >= fallar_tras:
                            for f in en_vuelo:
                                f.cancel()
                            raise KeyboardInterrupt("interrupción simulada")
        except BaseException as exc:
            estado = "interrumpido" if isinstance(exc, KeyboardInterrupt) else "error"
            con.execute("UPDATE trabajos SET estado=?, mensaje=?, segundos_activos=segundos_activos+? WHERE id=?",
                        (estado, f"{type(exc).__name__}: {exc}", time.perf_counter() - t0, trabajo_id))
            if estado == "error":
                raise
            return estado
        n_inc = con.execute("SELECT COUNT(*) FROM incidencias WHERE trabajo=?", (trabajo_id,)).fetchone()[0]
        estado = "revision" if n_inc else "completado"
        con.execute("UPDATE trabajos SET estado=?, terminado=?, segundos_activos=segundos_activos+?,"
                    " mensaje=? WHERE id=?",
                    (estado, time.time(), time.perf_counter() - t0,
                     f"{n_inc} incidencias pendientes de revisión" if n_inc else None, trabajo_id))
    _cerrar_manifiesto(trabajo_id)
    return estado


def _publicar(con, trabajo_id, u):
    con.execute("BEGIN")
    con.execute("INSERT OR REPLACE INTO unidades VALUES (?,?,?,?,?,?,?,?,?,?)",
                (trabajo_id, u["particion"], u["tramo"], u["filas"], u["bytes"], u["sha256"], u["archivo"],
                 u["segundos"], u["rss_max"], u["cpu"]))
    con.execute("DELETE FROM incidencias WHERE trabajo=? AND particion=? AND tramo=?",
                (trabajo_id, u["particion"], u["tramo"]))
    con.executemany("INSERT INTO incidencias VALUES (?,?,?,?,?)",
                    [(trabajo_id, u["particion"], u["tramo"], i["registro"], i["detalle"]) for i in u["incidencias"]])
    con.execute("COMMIT")


def _cerrar_manifiesto(trabajo_id):
    ruta = carpeta(trabajo_id) / "manifiesto.json"
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    datos["resultado"] = estado(trabajo_id)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def estado(trabajo_id):
    with closing(_bd()) as con:
        t = con.execute("SELECT * FROM trabajos WHERE id=?", (trabajo_id,)).fetchone()
        if t is None:
            raise KeyError(trabajo_id)
        us = con.execute("SELECT * FROM unidades WHERE trabajo=? ORDER BY particion, tramo", (trabajo_id,)).fetchall()
        inc = con.execute("SELECT registro, detalle FROM incidencias WHERE trabajo=? LIMIT 200", (trabajo_id,)).fetchall()
    total_unidades = len(unidades(t["cantidad"], t["formato"]))
    filas = sum(u["filas"] for u in us)
    bytes_ = sum(u["bytes"] for u in us)
    activos = t["segundos_activos"] or 0
    return {
        "id": t["id"], "plantilla": t["plantilla"], "huella": t["huella"], "cantidad": t["cantidad"],
        "semilla": t["semilla"], "formato": t["formato"], "estado": t["estado"], "mensaje": t["mensaje"],
        "trabajadores": t["trabajadores"], "reanudaciones": t["reanudaciones"], "creado": t["creado"],
        "unidades": {"publicadas": len(us), "total": total_unidades},
        "filas": filas, "bytes": bytes_, "progreso": filas / t["cantidad"],
        "metricas": {
            "segundos_activos": round(activos, 3),
            "filas_por_segundo": round(filas / activos, 1) if activos and t["estado"] in {"completado", "revision"} else None,
            "bytes_por_unidad": round(bytes_ / filas, 2) if filas else None,
            "rss_max_mb": round(max((u["rss_max"] for u in us), default=0) / 2**20, 1),
            "cpu_segundos": round(sum(u["cpu"] for u in us), 3),
        },
        "archivos": [{"archivo": u["archivo"], "filas": u["filas"], "bytes": u["bytes"], "sha256": u["sha256"]} for u in us],
        "incidencias": [dict(i) for i in inc],
    }


def listar(limite=50):
    with closing(_bd()) as con:
        return [dict(r) for r in con.execute(
            "SELECT id, plantilla, cantidad, semilla, formato, estado, creado FROM trabajos ORDER BY creado DESC LIMIT ?",
            (limite,))]


def principal(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.trabajos")
    sub = ap.add_subparsers(dest="orden", required=True)
    c = sub.add_parser("crear")
    c.add_argument("plantilla"), c.add_argument("cantidad", type=int), c.add_argument("semilla", type=int)
    c.add_argument("formato"), c.add_argument("--trabajadores", type=int, default=1)
    e = sub.add_parser("ejecutar")
    e.add_argument("id"), e.add_argument("--trabajadores", type=int)
    s = sub.add_parser("estado")
    s.add_argument("id")
    a = ap.parse_args(argv)
    if a.orden == "crear":
        print(crear(a.plantilla, a.cantidad, a.semilla, a.formato, a.trabajadores))
    elif a.orden == "ejecutar":
        print(ejecutar(a.id, a.trabajadores))
    else:
        r = estado(a.id)
        r.pop("archivos")
        print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    principal()
