"""Alta desde el frontal: documentos de ejemplo (PDF/imagen) y datos o esquemas de ejemplo."""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pandas as pd
import yaml
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import inferencia, replica
from .trabajos import directorio_datos

router = APIRouter()
MAX_REPLICAS = 500


def _templates():
    from .main import templates
    return templates


def carpeta_plantillas():
    return directorio_datos() / "plantillas"


@router.get("/alta", response_class=HTMLResponse)
def alta(request: Request, error: str | None = None):
    return _templates().TemplateResponse(request=request, name="alta.html", context={
        "seccion": "alta", "muestras": replica.listar(), "error": error})


@router.post("/alta/muestras")
async def subir_muestra(archivo: UploadFile = File(...)):
    try:
        muestra_id = replica.leer_muestra(await archivo.read(), archivo.filename or "muestra")
    except (ValueError, RuntimeError) as exc:
        return RedirectResponse(f"/alta?error={exc}", status_code=303)
    return RedirectResponse(f"/alta/muestras/{muestra_id}", status_code=303)


@router.get("/alta/muestras/{muestra_id}", response_class=HTMLResponse)
def editor(request: Request, muestra_id: str):
    try:
        lec = replica.lectura(muestra_id)
    except (KeyError, FileNotFoundError):
        return HTMLResponse("Muestra no encontrada", status_code=404)
    return _templates().TemplateResponse(request=request, name="editor.html", context={
        "seccion": "alta", "lectura": lec, "tipos": replica.TIPOS, "max_replicas": MAX_REPLICAS})


@router.get("/alta/muestras/{muestra_id}/pagina/{n}.png")
def pagina_png(muestra_id: str, n: int):
    try:
        return Response(replica.imagen_pagina(muestra_id, n), media_type="image/png")
    except (KeyError, FileNotFoundError, IndexError):
        return Response(status_code=404)


@router.get("/api/muestras/{muestra_id}")
def api_muestra(muestra_id: str):
    try:
        return {"lectura": replica.lectura(muestra_id), "plantilla": replica.cargar_plantilla(muestra_id)}
    except (KeyError, FileNotFoundError):
        return JSONResponse({"error": "no encontrada"}, status_code=404)


@router.post("/api/muestras/{muestra_id}/plantilla")
async def api_guardar(muestra_id: str, request: Request):
    cuerpo = await request.json()
    try:
        # Los enlaces automáticos se recalculan en cada guardado.
        campos = [c for c in cuerpo["campos"] if not c.get("origen")]
        return replica.guardar_plantilla(muestra_id, campos, cuerpo.get("nombre"))
    except (KeyError, ValueError, TypeError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)


@router.get("/alta/muestras/{muestra_id}/generar")
def generar(muestra_id: str, cantidad: int = 10, semilla: int = 42, ocr: bool = False):
    if not 1 <= cantidad <= MAX_REPLICAS or semilla < 0:
        return JSONResponse({"error": f"cantidad entre 1 y {MAX_REPLICAS}; semilla ≥ 0"}, status_code=422)
    try:
        contenido, informe = replica.generar(muestra_id, cantidad, semilla, verificar_ocr=ocr)
    except (KeyError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    r = informe["resumen"]
    return Response(contenido, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="replicas-{muestra_id}-{cantidad}-s{semilla}.zip"',
        "X-Verificacion": f"{r['con_fallos']} documentos con fallos; {r['testigos_en_fondo']} testigos en el fondo"})


# ------------------------------------------------------------------ esquemas y datos de ejemplo
@router.post("/alta/esquemas")
async def subir_esquema(archivo: UploadFile = File(...)):
    """YAML/JSON con un esquema, o CSV/JSON/XLSX con datos de ejemplo de los que se infiere."""
    nombre = Path(archivo.filename or "datos.csv")
    clave = normalizar_clave(nombre.stem)
    contenido = await archivo.read()
    try:
        definicion = _definicion(nombre.suffix.lower(), contenido, nombre.stem)
        guardar_definicion(clave, yaml.safe_dump(definicion, allow_unicode=True, sort_keys=False))
    except Exception as exc:  # noqa: BLE001 — cualquier error de lectura se muestra al operador
        return RedirectResponse(f"/alta?error={type(exc).__name__}: {exc}"[:400], status_code=303)
    return RedirectResponse(f"/?plantilla={clave}&cantidad=1000", status_code=303)


def normalizar_clave(texto):
    clave = re.sub(r"[^a-z0-9_]", "_", texto.strip().lower()).strip("_") or "inferida"
    return clave if clave[0].isalpha() else "p_" + clave


def validar_texto(clave, texto):
    """Carga un YAML/JSON de plantilla sin registrarlo: valida el esquema y genera 200 filas."""
    from . import motor
    destino = carpeta_plantillas()
    destino.mkdir(parents=True, exist_ok=True)
    temporal = destino / f".{clave}.yaml.tmp"
    temporal.write_text(texto, encoding="utf-8")
    try:
        return motor.cargar_archivo(temporal, clave)
    finally:
        temporal.unlink(missing_ok=True)


def guardar_definicion(clave, texto):
    """Valida y guarda en datos/plantillas/; la plantilla queda disponible en el generador."""
    from . import main
    ruta = carpeta_plantillas() / f"{clave}.yaml"
    if clave in main.catalogo and not ruta.exists():
        raise ValueError(f"Ya existe una plantilla integrada llamada «{clave}»: elige otro nombre")
    nueva = validar_texto(clave, texto)
    ruta.write_text(texto, encoding="utf-8")
    main.catalogo[clave] = nueva
    return nueva


# ------------------------------------------------------------------ ayuda: cómo escribir una plantilla
EJEMPLO = (Path(__file__).parent / "ejemplos" / "pedidos.yaml")


def _ayuda(request, texto, clave, **contexto):
    return _templates().TemplateResponse(request=request, name="ayuda_plantillas.html", context={
        "seccion": "ayuda", "texto": texto, "clave": clave, **contexto},
        status_code=422 if contexto.get("error") else 200)


@router.get("/ayuda/plantillas", response_class=HTMLResponse)
def ayuda_plantillas(request: Request):
    return _ayuda(request, EJEMPLO.read_text(encoding="utf-8"), "pedidos_prueba")


@router.get("/ayuda/plantillas/ejemplo.yaml")
def ejemplo_yaml():
    return Response(EJEMPLO.read_bytes(), media_type="application/yaml",
                    headers={"Content-Disposition": 'attachment; filename="pedidos.yaml"'})


@router.post("/ayuda/plantillas", response_class=HTMLResponse)
async def probar_plantilla(request: Request):
    from . import motor
    formulario = await request.form()
    texto, clave = str(formulario.get("texto", "")), normalizar_clave(str(formulario.get("clave", "")))
    try:
        if formulario.get("accion") == "guardar":
            guardar_definicion(clave, texto)
            return RedirectResponse(f"/?plantilla={clave}&cantidad=1000", status_code=303)
        plantilla = validar_texto(clave, texto)
    except yaml.YAMLError as exc:
        return _ayuda(request, texto, clave, error=f"El YAML no es válido: {exc}")
    except Exception as exc:  # noqa: BLE001 — el error se enseña tal cual para corregir la plantilla
        return _ayuda(request, texto, clave, error=str(exc))
    muestra = motor.generar_particion(plantilla, 42, 0, 5)
    return _ayuda(request, texto, clave, plantilla=plantilla, muestra=muestra)


def _definicion(ext, contenido, nombre):
    if ext in {".yaml", ".yml"}:
        return yaml.safe_load(contenido.decode("utf-8"))
    if ext == ".json":
        datos = json.loads(contenido.decode("utf-8"))
        if isinstance(datos, dict) and "campos" in datos:
            return datos  # ya es un esquema
        return inferencia.esquema_desde_tabla(pd.json_normalize(datos), nombre)
    if ext == ".csv":
        muestra = contenido[:4096].decode("utf-8", "replace")
        separador = ";" if muestra.count(";") > muestra.count(",") else ","
        return inferencia.esquema_desde_tabla(pd.read_csv(io.BytesIO(contenido), sep=separador), nombre)
    if ext in {".xlsx", ".xls"}:
        return inferencia.esquema_desde_tabla(pd.read_excel(io.BytesIO(contenido)), nombre)
    raise ValueError("Formato no admitido: usa YAML, JSON, CSV o Excel")
