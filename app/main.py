import io
import os
import re
import zipfile

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from . import contabilidad, documentos, exportar, trabajos
from .esquema import Solicitud
from .motor import RAIZ, cargar, filas, generar_particion

app = FastAPI(title="AXActitud · Datos sintéticos")
templates = Jinja2Templates(directory=RAIZ / "templates")
templates.env.filters["euros"] = contabilidad.euros
templates.env.filters["numero_es"] = lambda n: f"{n:,}".replace(",", ".")
templates.env.filters["decimal_es"] = lambda v, d=1: f"{v:,.{d}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
templates.env.filters["fecha_corta"] = contabilidad.fecha_corta
templates.env.globals["rol"] = documentos.entorno().globals["rol"]
app.mount("/static", StaticFiles(directory=RAIZ / "static"), name="static")
catalogo = cargar()
for plantilla in catalogo.values():
    if plantilla.documento:
        templates.env.get_template("documentos/" + plantilla.documento)

MAX_PDF_DIRECTO = 500
UMBRAL_TRABAJO = 200_000  # por encima, se recomienda un trabajo en segundo plano
MENSAJES = {
    "cantidad": "Introduce un número entero de registros mayor que cero.",
    "semilla": "Introduce un número entero no negativo como semilla.",
}


def parametros(request):
    q = request.query_params
    return {"plantilla": q.get("plantilla", "clientes"), "cantidad": q.get("cantidad", "10000"),
            "semilla": q.get("semilla", "42")}


def validar(datos):
    if datos["plantilla"] not in catalogo:
        raise ValueError("Elige una plantilla disponible.")
    try:
        solicitud = Solicitud(**datos)
    except ValidationError as exc:
        campo = exc.errors()[0]["loc"][0]
        raise ValueError(MENSAJES.get(campo, "Revisa la solicitud.")) from None
    return catalogo[solicitud.plantilla], solicitud.cantidad, solicitud.semilla


def pagina(request, datos, error=None, **contexto):
    return templates.TemplateResponse(
        request=request, name="generador.html",
        context={"datos": datos, "catalogo": catalogo, "error": error, "seccion": "generador", **contexto},
        status_code=422 if error else 200,
    )


@app.get("/", response_class=HTMLResponse)
def inicio(request: Request):
    datos = parametros(request)
    try:
        plantilla, cantidad, semilla = validar(datos)
    except ValueError as exc:
        return pagina(request, datos, str(exc))
    muestra = generar_particion(plantilla, semilla, 0, min(cantidad, 5))
    documento = bool(plantilla.documento and request.query_params.get("vista") == "documento")
    return pagina(request, datos, plantilla=plantilla, cantidad=cantidad, muestra=muestra,
                  ver_documento=documento, unidad=plantilla.unidad, formatos=exportar.formatos(plantilla),
                  max_pdf=MAX_PDF_DIRECTO, umbral_trabajo=UMBRAL_TRABAJO)


def exportacion(plantilla, cantidad, semilla, formato):
    documentos_html = None
    if formato == "html":
        documentos_html = (templates.env.get_template("documentos/inicio.html"),
                           templates.env.get_template("documentos/" + plantilla.documento))
    exp = exportar.Exportador(plantilla, formato, documentos_html)
    yield exp.inicio()
    lote = []
    for fila in filas(plantilla, cantidad, semilla):
        lote.append(fila)
        if len(lote) == 256:
            yield exp.bloque(lote)
            lote = []
    if lote:
        yield exp.bloque(lote)
    yield exp.fin()


def zip_pdf(plantilla, cantidad, semilla):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for r in filas(plantilla, cantidad, semilla):
            datos, fallos = documentos.pdf_verificado(plantilla, r)
            if fallos:
                raise ValueError(f"{next(iter(r.values()))}: {fallos[0]}")
            z.writestr(f"{next(iter(r.values()))}.pdf", datos)
    return buf.getvalue()


@app.get("/descargar", response_class=StreamingResponse)
def descargar(request: Request):
    datos = parametros(request)
    formato = request.query_params.get("formato", "csv")
    try:
        plantilla, cantidad, semilla = validar(datos)
        if formato not in exportar.formatos(plantilla):
            raise ValueError("Elige un formato disponible para esa plantilla.")
        if formato == "pdf" and cantidad > MAX_PDF_DIRECTO:
            raise ValueError(f"Para más de {MAX_PDF_DIRECTO} PDF crea un trabajo en segundo plano.")
    except ValueError as exc:
        return pagina(request, datos, str(exc))
    nombre = f"{plantilla.clave}-{cantidad}-s{semilla}"
    if formato.startswith("csv-"):
        nombre += "-" + formato[4:]
    nombre += "." + exportar.extension(formato)
    cabeceras = {"Content-Disposition": f'attachment; filename="{nombre}"'}
    if formato == "pdf":
        try:
            return Response(zip_pdf(plantilla, cantidad, semilla), media_type="application/zip", headers=cabeceras)
        except ValueError as exc:
            return pagina(request, datos, f"Un documento no supera la verificación: {exc}")
    return StreamingResponse(exportacion(plantilla, cantidad, semilla, formato),
                             media_type=exportar.mime(formato), headers=cabeceras)


@app.get("/documento.pdf")
def documento_pdf(request: Request):
    datos = parametros(request)
    try:
        plantilla, cantidad, semilla = validar(datos)
        if not plantilla.pdf:
            raise ValueError("Esta plantilla no tiene maquetador PDF.")
    except ValueError as exc:
        return pagina(request, datos, str(exc))
    r = generar_particion(plantilla, semilla, 0, 1)[0]
    contenido, fallos = documentos.pdf_verificado(plantilla, r)
    return Response(contenido, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{next(iter(r.values()))}.pdf"',
                             "X-Verificacion": "ok" if not fallos else f"{len(fallos)} discrepancias"})


# ------------------------------------------------------------------ trabajos en segundo plano
def pagina_trabajos(request, previo=None, error=None):
    lista = trabajos.listar()
    for t in lista:
        try:
            t["progreso"] = trabajos.estado(t["id"])["progreso"]
        except KeyError:
            t["progreso"] = 0
    q = request.query_params
    previo = previo or {"plantilla": q.get("plantilla", "clientes"), "cantidad": q.get("cantidad", "1000000"),
                        "semilla": q.get("semilla", "42"), "formato": q.get("formato", "csv"),
                        "trabajadores": q.get("trabajadores", str(max(1, (os.cpu_count() or 2) // 2)))}
    return templates.TemplateResponse(request=request, name="trabajos.html", status_code=422 if error else 200, context={
        "trabajos": lista, "catalogo": catalogo, "seccion": "trabajos", "previo": previo, "error": error,
        "nucleos": os.cpu_count() or 1,
        "formatos": {k: {f: n for f, n in exportar.formatos(p).items() if f not in {"json", "html"}}
                     for k, p in catalogo.items()}})


@app.get("/trabajos", response_class=HTMLResponse)
def lista_trabajos(request: Request):
    return pagina_trabajos(request)


@app.post("/trabajos")
def crear_trabajo(request: Request, plantilla: str = Form(...), cantidad: str = Form(...), semilla: str = Form(...),
                  formato: str = Form(...), trabajadores: int = Form(1)):
    previo = {"plantilla": plantilla, "cantidad": cantidad, "semilla": semilla, "formato": formato,
              "trabajadores": str(trabajadores)}
    try:
        p, n, s = validar({"plantilla": plantilla, "cantidad": cantidad, "semilla": semilla})
        trabajo_id = trabajos.crear(p.clave, n, s, formato, max(1, min(trabajadores, 32)), catalogo)
    except ValueError as exc:
        return pagina_trabajos(request, previo, str(exc))
    trabajos.lanzar(trabajo_id)
    return RedirectResponse(f"/trabajos/{trabajo_id}", status_code=303)


def _trabajo_valido(trabajo_id):
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", trabajo_id):
        raise KeyError(trabajo_id)
    return trabajos.estado(trabajo_id)


@app.get("/trabajos/{trabajo_id}", response_class=HTMLResponse)
def ver_trabajo(request: Request, trabajo_id: str):
    try:
        t = _trabajo_valido(trabajo_id)
    except KeyError:
        return HTMLResponse("Trabajo no encontrado", status_code=404)
    return templates.TemplateResponse(request=request, name="trabajo.html",
                                      context={"t": t, "seccion": "trabajos"})


@app.get("/api/trabajos/{trabajo_id}")
def api_trabajo(trabajo_id: str):
    try:
        return _trabajo_valido(trabajo_id)
    except KeyError:
        return JSONResponse({"error": "no encontrado"}, status_code=404)


@app.post("/trabajos/{trabajo_id}/reanudar")
def reanudar(trabajo_id: str):
    try:
        t = _trabajo_valido(trabajo_id)
    except KeyError:
        return JSONResponse({"error": "no encontrado"}, status_code=404)
    if t["estado"] in {"interrumpido", "error", "pendiente"}:
        trabajos.lanzar(trabajo_id)
    return RedirectResponse(f"/trabajos/{trabajo_id}", status_code=303)


@app.get("/trabajos/{trabajo_id}/archivos/{nombre}")
def archivo_trabajo(trabajo_id: str, nombre: str):
    try:
        _trabajo_valido(trabajo_id)
    except KeyError:
        return JSONResponse({"error": "no encontrado"}, status_code=404)
    if not re.fullmatch(r"(parte-\d{6}-\d{3}\.(csv|jsonl|sql|zip)|manifiesto\.json|000-esquema\.sql)", nombre):
        return JSONResponse({"error": "archivo no válido"}, status_code=404)
    ruta = trabajos.carpeta(trabajo_id) / nombre
    if not ruta.exists():
        return JSONResponse({"error": "no encontrado"}, status_code=404)
    return FileResponse(ruta, filename=nombre)


from . import alta  # noqa: E402  (registra las rutas del editor de diseños)

app.include_router(alta.router)
