"""Genera las capturas de pantalla del README en docs/capturas/.

    python herramientas/capturas.py [ruta_foto_ticket]

Prepara un entorno de datos aparte (no toca datos/): facturas de ensayo ficticias,
una foto de ticket con sus campos marcados y un trabajo de 1M. Arranca la app con ese
entorno, fotografía cada pantalla con Edge en modo headless y compone las
comparativas original → réplica.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
SALIDA = RAIZ / "docs" / "capturas"
DATOS = Path(tempfile.mkdtemp(prefix="AXActitud-capturas-"))
os.environ["AXActitud_DATOS"] = str(DATOS)
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PUERTO = 8014

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app import documentos, motor, replica, trabajos, verificar  # noqa: E402


def caja(lectura, nombre, fragmento, tipo=None, formula=""):
    w = next(w for w in lectura["paginas"][0]["palabras"] if fragmento in w["texto"])
    return {"nombre": nombre, "tipo": tipo or w["tipo_sugerido"], "pagina": 0, "original": w["texto"],
            "formula": formula, "tam": w["tam"], "bbox": [w["x0"], w["top"], w["x1"], w["bottom"]]}


def secuencia(lectura, nombre, texto, tipo=None):
    palabras = lectura["paginas"][0]["palabras"]
    partes = texto.split()
    for i in range(len(palabras)):
        g = palabras[i:i + len(partes)]
        if [w["texto"] for w in g] == partes:
            return {"nombre": nombre, "tipo": tipo or g[0]["tipo_sugerido"], "pagina": 0, "original": texto,
                    "formula": "", "tam": max(w["tam"] for w in g),
                    "bbox": [g[0]["x0"], min(w["top"] for w in g), g[-1]["x1"], max(w["bottom"] for w in g)]}
    raise LookupError(texto)


def preparar(foto_ticket):
    from herramientas.muestras_proveedor import principal as crear_muestras
    ensayo = DATOS / "muestras-ensayo"
    testigos = crear_muestras(ensayo)
    numero, cliente, nif, direccion, _ = testigos["aliso-configuracion-1"]["personales"]
    pdf = (ensayo / "aliso-configuracion-1.pdf").read_bytes()
    factura = replica.leer_muestra(pdf, "factura-proveedor.pdf")
    lec = replica.lectura(factura)
    fecha = next(w["texto"] for w in lec["paginas"][0]["palabras"] if w["tipo_sugerido"] == "fecha")
    replica.guardar_plantilla(factura, [
        secuencia(lec, "numero", numero), caja(lec, "fecha", fecha), secuencia(lec, "cliente", cliente, "persona"),
        secuencia(lec, "cliente_nif", nif), secuencia(lec, "direccion", direccion, "direccion"),
        {"nombre": "firma", "tipo": "eliminar", "pagina": 0, "bbox": [50, 690, 300, 780], "original": ""},
        {"nombre": "sello", "tipo": "eliminar", "pagina": 0, "bbox": [215, 695, 315, 740], "original": ""}])
    ticket = None
    if foto_ticket and Path(foto_ticket).exists():
        ticket = replica.leer_muestra(Path(foto_ticket).read_bytes(), "foto-ticket.png")
        lt = replica.lectura(ticket)
        replica.guardar_plantilla(ticket, [
            caja(lt, "restaurante", "Restaurant"), caja(lt, "fecha", "/20"), caja(lt, "merchant_id", "9hq"),
            caja(lt, "transaccion", "#e6"), caja(lt, "tarjeta", "0041"), caja(lt, "autorizacion", "8195"),
            caja(lt, "subtotal", "25.23", "importe"), caja(lt, "propina", "3.78", "importe"),
            caja(lt, "total", "29.01", "formula", "subtotal + propina")])
    catalogo = motor.cargar()
    t = trabajos.crear("clientes", 1_000_000, 42, "csv", 7, catalogo)
    trabajos.ejecutar(t, 7)
    t2 = trabajos.crear("contratos", 250, 42, "pdf", 1, catalogo)
    trabajos.ejecutar(t2, 1)
    return factura, ticket, t


def comparativa(original, nueva, destino, titulos=("Original", "Réplica sintética"), alto=900):
    imgs = [im.convert("RGB") for im in (original, nueva)]
    imgs = [im.resize((int(im.width * alto / im.height), alto)) for im in imgs]
    margen, cabecera = 28, 56
    ancho = sum(im.width for im in imgs) + margen * 3
    lienzo = Image.new("RGB", (ancho, alto + cabecera + margen), (245, 246, 251))
    dibujo = ImageDraw.Draw(lienzo)
    try:
        fuente = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 26)
    except OSError:
        fuente = ImageFont.load_default(size=26)
    x = margen
    for im, titulo in zip(imgs, titulos):
        dibujo.text((x, 16), titulo, fill=(0, 0, 143), font=fuente)
        lienzo.paste(im, (x, cabecera))
        dibujo.rectangle([x - 1, cabecera - 1, x + im.width, cabecera + im.height], outline=(218, 220, 235))
        x += im.width + margen
    lienzo.save(destino, optimize=True)


def png_pdf(datos, pagina=0, dpi=110):
    return Image.fromarray(verificar.renderizar(datos, pagina, dpi))


def capturar(ruta, nombre, alto=1000):
    perfil = Path(tempfile.mkdtemp(prefix="edge-"))
    destino = SALIDA / nombre
    destino.unlink(missing_ok=True)
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={perfil}",
                    "--virtual-time-budget=5000", f"--window-size=1440,{alto}", f"--screenshot={destino}",
                    f"http://127.0.0.1:{PUERTO}{ruta}"], capture_output=True, timeout=120)
    for _ in range(60):  # Edge termina de escribir el archivo después de devolver el control
        if destino.exists() and destino.stat().st_size > 0:
            break
        time.sleep(0.5)
    time.sleep(1)
    shutil.rmtree(perfil, ignore_errors=True)
    print("  ", nombre, (SALIDA / nombre).exists())


def principal():
    SALIDA.mkdir(parents=True, exist_ok=True)
    foto = sys.argv[1] if len(sys.argv) > 1 else None
    print("Preparando datos en", DATOS)
    factura, ticket, trabajo = preparar(foto)

    # Comparativas original → réplica
    d = replica.carpeta(factura)
    contenido, _ = replica.generar(factura, 2, 7)
    z = zipfile.ZipFile(io.BytesIO(contenido))
    comparativa(png_pdf((d / "original.pdf").read_bytes()), png_pdf(z.read("replica-00001.pdf")),
                SALIDA / "replica-factura.png")
    if ticket:
        contenido, _ = replica.generar(ticket, 2, 42)
        z = zipfile.ZipFile(io.BytesIO(contenido))
        original = Image.open(replica.carpeta(ticket) / "original.png")
        comparativa(original, Image.open(io.BytesIO(z.read("replica-00001.png"))), SALIDA / "replica-ticket.png")

    # Documentos del maquetador propio: factura de dos páginas y contrato
    catalogo = motor.cargar()
    larga = next(r for r in motor.filas(catalogo["facturas"], 500, 7) if len(r["lineas"]) > 40)
    pdf, _ = documentos.pdf_verificado(catalogo["facturas"], larga)
    comparativa(png_pdf(pdf, 0), png_pdf(pdf, 1), SALIDA / "factura-pdf.png", ("Página 1", "Página 2 (continuación)"))
    contrato = next(motor.filas(catalogo["contratos"], 1, 42))
    pdf, _ = documentos.pdf_verificado(catalogo["contratos"], contrato)
    comparativa(png_pdf(pdf, 0), png_pdf(pdf, 2), SALIDA / "contrato-pdf.png", ("Página 1", "Anexo"))

    # Pantallas de la app
    servidor = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PUERTO)],
                                cwd=RAIZ, env={**os.environ}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/", timeout=2)
                break
            except OSError:
                time.sleep(1)
        print("Capturando pantallas")
        capturar("/?plantilla=clientes&cantidad=10000&semilla=42", "generador-clientes.png", 900)
        capturar("/?plantilla=facturas&cantidad=1000000&semilla=42", "generador-facturas.png", 1000)
        capturar("/?plantilla=facturas&cantidad=10&semilla=42&vista=documento", "generador-documento.png", 1000)
        capturar("/trabajos", "trabajos.png", 900)
        capturar(f"/trabajos/{trabajo}", "trabajo-detalle.png", 1150)
        capturar("/alta", "alta.png", 1000)
        capturar(f"/alta/muestras/{factura}", "editor-factura.png", 1100)
        if ticket:
            capturar(f"/alta/muestras/{ticket}", "editor-ticket.png", 1100)
        capturar("/ayuda/plantillas", "ayuda-plantillas.png", 1000)
    finally:
        servidor.terminate()
        servidor.wait(timeout=20)
    shutil.rmtree(DATOS, ignore_errors=True)
    print("Capturas en", SALIDA)


if __name__ == "__main__":
    principal()
