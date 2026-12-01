"""Criterios de aceptación del plan, reducidos a pruebas automáticas de la prueba de concepto."""
import csv
import io
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("AXActitud_DATOS", tempfile.mkdtemp(prefix="AXActitud-pruebas-"))

import pandas as pd  # noqa: E402

from app import contabilidad, documentos, exportar, inferencia, motor, replica, saneado, trabajos  # noqa: E402
from app.esquema import PerfilCalculo  # noqa: E402

CATALOGO = motor.cargar()


class Calculo(unittest.TestCase):
    def test_caso_del_plan(self):
        # Tres unidades a 19,95 € con IVA al 21 %: base 5.985, cuota 1.257, total 7.242 céntimos.
        lineas = [{"cantidad": 3, "precio_centimos": 1995, "descuento_pct": 0, "iva_pct": 21}]
        t = contabilidad.calcular_lineas(lineas, PerfilCalculo())
        self.assertEqual((t["base"], t["iva"], t["total"]), (5985, 1257, 7242))
        self.assertEqual(contabilidad.euros(7242), "72,42\xa0€")
        self.assertEqual(contabilidad.leer_importe("72,42 €"), 7242)

    def test_redondeo_por_linea_frente_a_base_agrupada(self):
        lineas = [{"cantidad": 1, "precio_centimos": 3, "descuento_pct": 0, "iva_pct": 21} for _ in range(2)]
        por_linea = contabilidad.calcular_lineas([dict(l) for l in lineas], PerfilCalculo(redondeo="por_linea"))
        agrupada = contabilidad.calcular_lineas([dict(l) for l in lineas], PerfilCalculo(redondeo="base_agrupada"))
        self.assertEqual((por_linea["iva"], agrupada["iva"]), (2, 1))

    def test_importes_en_letras(self):
        self.assertEqual(contabilidad.importe_en_letras(2100000), "veintiún mil euros")
        self.assertEqual(contabilidad.importe_en_letras(20100000), "doscientos un mil euros")
        self.assertEqual(contabilidad.importe_en_letras(100), "un euro")
        self.assertEqual(contabilidad.importe_en_letras(2101), "veintiún euros con un céntimo")
        self.assertEqual(contabilidad.importe_en_letras(100000000), "un millón de euros")


class Clientes(unittest.TestCase):
    def test_10000_clientes(self):
        p = CATALOGO["clientes"]
        datos = list(motor.filas(p, 10_000, 42))
        self.assertEqual(len({r["id"] for r in datos}), 10_000)
        self.assertEqual(len({r["poliza"] for r in datos}), 10_000)
        self.assertEqual(datos, list(motor.filas(p, 10_000, 42)))  # reproducible
        self.assertNotEqual(datos, list(motor.filas(p, 10_000, 43)))
        # Equivalencia CSV / JSON / SQL
        exp = {f: exportar.Exportador(p, f) for f in ("csv", "json", "sql")}
        texto = {f: e.inicio() + e.bloque(datos) + e.fin() for f, e in exp.items()}
        self.assertEqual(json.loads(texto["json"]), datos)
        self.assertEqual(list(csv.DictReader(io.StringIO(texto["csv"]))), datos)
        db = sqlite3.connect(":memory:")
        db.executescript(texto["sql"])
        self.assertEqual(db.execute("SELECT * FROM clientes ORDER BY rowid").fetchall(), [tuple(r.values()) for r in datos])

    def test_particiones_independientes(self):
        p = CATALOGO["facturas"]
        lote = list(motor.filas(p, motor.TAMANO_PARTICION + 50, 5))
        self.assertEqual(list(motor.filas(p, 7, 5)), lote[:7])  # vista previa = inicio del lote
        self.assertEqual(motor.generar_particion(p, 5, 1, 50), lote[motor.TAMANO_PARTICION:])

    def test_regla_incumplida(self):
        datos = {"nombre": "x", "unidad": "x", "reglas": ["b > a"],
                 "campos": {"a": {"etiqueta": "a", "tipo": "entero", "min": 5, "max": 10},
                            "b": {"etiqueta": "b", "tipo": "entero", "min": 0, "max": 5}}}
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "x.json"
            ruta.write_text(json.dumps(datos), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Regla incumplida"):
                motor.cargar_archivo(ruta)


class Inferencia(unittest.TestCase):
    def test_esquema_desde_tabla(self):
        n = 400
        df = pd.DataFrame({
            "id": [f"CLI-{i:05d}" for i in range(n)],
            "importe": [round(10 + (i * 37 % 500) * 1.17, 2) for i in range(n)],
            "unidades": [1 + i % 9 for i in range(n)],
            "provincia": ["Madrid" if i % 3 else "Sevilla" for i in range(n)],
            "alta": [f"2024-{1 + i % 12:02d}-{1 + i % 28:02d}" for i in range(n)],
            "nombre_cliente": [f"Persona {i}" for i in range(n)],
        })
        esq = inferencia.esquema_desde_tabla(df)
        c = esq["campos"]
        self.assertEqual((c["id"]["tipo"], c["id"]["prefijo"], c["id"]["ancho"]), ("secuencia", "CLI-", 5))
        self.assertEqual(c["importe_centimos"]["tipo"], "entero")
        self.assertTrue(c["importe_centimos"]["moneda"])
        self.assertEqual(c["unidades"]["tipo"], "opcion")
        self.assertAlmostEqual(c["provincia"]["pesos"][0], 2 / 3, places=2)
        self.assertEqual((c["alta"]["tipo"], c["alta"]["desde"]), ("fecha", "2024-01-01"))
        self.assertEqual(c["nombre_cliente"]["tipo"], "persona")
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "inferida.json"
            ruta.write_text(json.dumps(esq), encoding="utf-8")
            plantilla = motor.cargar_archivo(ruta)
            filas = list(motor.filas(plantilla, 500, 1))
            self.assertTrue(all(c["importe_centimos"]["min"] <= f["importe_centimos"] <= c["importe_centimos"]["max"]
                                for f in filas))


class Documentos(unittest.TestCase):
    def test_facturas_corta_y_de_varias_paginas(self):
        p = CATALOGO["facturas"]
        datos = sorted(motor.filas(p, 300, 7), key=lambda r: len(r["lineas"]))
        for r in (datos[0], datos[-1]):
            pdf, fallos = documentos.pdf_verificado(p, r)
            self.assertEqual(fallos, [], r["numero"])
        self.assertGreater(len(datos[-1]["lineas"]), 36)  # obliga a una página de continuación

    def test_contratos(self):
        p = CATALOGO["contratos"]
        for r in motor.filas(p, 5, 2):
            self.assertEqual(documentos.pdf_verificado(p, r)[1], [])


class Trabajos(unittest.TestCase):
    def test_interrumpir_reanudar_y_trabajadores(self):
        cantidad = motor.TAMANO_PARTICION * 3 + 123
        a = trabajos.crear("clientes", cantidad, 9, "csv", 1, CATALOGO)
        self.assertEqual(trabajos.ejecutar(a, 1, fallar_tras=2), "interrumpido")
        self.assertEqual(trabajos.estado(a)["unidades"]["publicadas"], 2)
        self.assertEqual(trabajos.ejecutar(a, 1), "completado")
        b = trabajos.crear("clientes", cantidad, 9, "csv", 2, CATALOGO)
        self.assertEqual(trabajos.ejecutar(b, 2), "completado")
        ea, eb = trabajos.estado(a), trabajos.estado(b)
        self.assertEqual(ea["reanudaciones"], 1)
        self.assertEqual([x["sha256"] for x in ea["archivos"]], [x["sha256"] for x in eb["archivos"]])
        ids = []
        for x in ea["archivos"]:
            with open(trabajos.carpeta(a) / x["archivo"], encoding="utf-8") as f:
                ids += [fila["id"] for fila in csv.DictReader(f)]
        self.assertEqual(len(ids), cantidad)
        self.assertEqual(len(set(ids)), cantidad)  # sin pérdidas ni duplicados

    def test_trabajo_pdf_con_verificacion(self):
        t = trabajos.crear("contratos", 12, 4, "pdf", 1, CATALOGO)
        self.assertEqual(trabajos.ejecutar(t), "completado")
        archivo = trabajos.estado(t)["archivos"][0]["archivo"]
        self.assertEqual(len(zipfile.ZipFile(trabajos.carpeta(t) / archivo).namelist()), 12)


class Replica(unittest.TestCase):
    """Alta de un PDF de ejemplo, saneado con testigos y réplicas verificadas."""

    @classmethod
    def setUpClass(cls):
        from herramientas.muestras_proveedor import principal
        cls.dir = Path(tempfile.mkdtemp(prefix="muestras-"))
        cls.testigos = principal(cls.dir)

    def test_el_inspector_encuentra_todos_los_testigos_del_original(self):
        caso = self.testigos["aliso-configuracion-1"]
        datos = (self.dir / caso["archivo"]).read_bytes()
        encontrados = {h["testigo"] for h in saneado.buscar_testigos(datos, caso["testigos"] + caso["personales"])}
        self.assertEqual(set(caso["testigos"] + caso["personales"]) - encontrados, set())

    def test_replicas_pdf_sin_testigos(self):
        caso = self.testigos["aliso-configuracion-1"]
        numero, cliente, nif, direccion, _ = caso["personales"]
        mid = replica.leer_muestra((self.dir / caso["archivo"]).read_bytes(), caso["archivo"])
        palabras = replica.lectura(mid)["paginas"][0]["palabras"]

        def caja(nombre, texto, tipo=None):
            partes = texto.split()
            for i in range(len(palabras)):
                g = palabras[i:i + len(partes)]
                if [w["texto"] for w in g] == partes:
                    return {"nombre": nombre, "tipo": tipo or g[0]["tipo_sugerido"], "pagina": 0, "original": texto,
                            "bbox": [g[0]["x0"], min(w["top"] for w in g), g[-1]["x1"], max(w["bottom"] for w in g)]}
            raise LookupError(texto)

        campos = [caja("numero", numero), caja("cliente", cliente, "persona"), caja("nif", nif),
                  caja("direccion", direccion, "direccion"),
                  {"nombre": "firma", "tipo": "eliminar", "pagina": 0, "bbox": [50, 690, 300, 780]},
                  {"nombre": "sello", "tipo": "eliminar", "pagina": 0, "bbox": [215, 695, 315, 740]}]
        plantilla = replica.guardar_plantilla(mid, campos)
        self.assertTrue(any(c["tipo"] == "qr" for c in plantilla["campos"]))  # QR detectado y sustituido
        contenido, informe = replica.generar(mid, 4, 3)
        self.assertEqual(informe["fondo"]["testigos"], [])
        inv = informe["fondo"]["inventario"]
        self.assertEqual((inv["revisiones"], inv["anotaciones"], inv["formulario"], inv["adjuntos"], inv["xmp"],
                          inv["javascript"], inv["marcadores"]), (1, [], [], [], False, False, False))
        self.assertEqual([d["fallos"] for d in informe["documentos"]], [[]] * 4)
        # Además, ninguno de los testigos ocultos del original llega a las réplicas.
        z = zipfile.ZipFile(io.BytesIO(contenido))
        for nombre in z.namelist():
            if nombre.endswith(".pdf"):
                self.assertEqual(saneado.buscar_testigos(z.read(nombre), caso["testigos"] + caso["personales"]), [])


if __name__ == "__main__":
    unittest.main()
