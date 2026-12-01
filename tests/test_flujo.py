import csv
import io
import json
import os
import sqlite3
import tempfile
import unittest

os.environ.setdefault("AXActitud_DATOS", tempfile.mkdtemp(prefix="AXActitud-pruebas-"))

from fastapi.testclient import TestClient  # noqa: E402

from app import contabilidad, exportar  # noqa: E402
from app.main import app, catalogo  # noqa: E402
from app.motor import filas  # noqa: E402


class Flujo(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def descargar(self, params, formato):
        r = self.client.get("/descargar", params={**params, "formato": formato})
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertIn("attachment", r.headers["content-disposition"])
        return r

    def test_preview_y_descargas(self):
        for clave, plantilla in catalogo.items():
            with self.subTest(clave=clave):
                params = {"plantilla": clave, "semilla": 9, "cantidad": 257}
                registros = list(filas(plantilla, 257, 9))
                preview = self.client.get("/", params=params)
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.context["muestra"], registros[:5])
                self.assertEqual(self.descargar(params, "json").json(), registros)
                lineas_json = [json.loads(l) for l in self.descargar(params, "jsonl").text.splitlines()]
                self.assertEqual(lineas_json, registros)
                escalares = list(plantilla.escalares)
                csv_rows = list(csv.DictReader(io.StringIO(self.descargar(params, "csv").text)))
                self.assertEqual(csv_rows, [{k: str(r[k]) for k in escalares} for r in registros])
                db = sqlite3.connect(":memory:")
                try:
                    db.executescript(self.descargar(params, "sql").text)
                    self.assertEqual(db.execute(f'SELECT * FROM "{clave}" ORDER BY rowid').fetchall(),
                                     [tuple(r[k] for k in escalares) for r in registros])
                    self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                    for lista in plantilla.listas:
                        n = db.execute(f'SELECT COUNT(*) FROM "{exportar.tabla_hija(plantilla, lista)}"').fetchone()[0]
                        self.assertEqual(n, sum(len(r[lista]) for r in registros))
                        hijo = list(csv.DictReader(io.StringIO(self.descargar(params, f"csv-{lista}").text)))
                        self.assertEqual(len(hijo), n)
                finally:
                    db.close()
                if plantilla.documento:
                    doc = self.client.get("/", params={**params, "vista": "documento"})
                    self.assertEqual(doc.status_code, 200)
                    html = self.descargar(params, "html").text
                    self.assertIn(next(iter(registros[0].values())), html)
                    self.assertEqual(html.count("<article "), 257)

    def test_reglas_factura(self):
        for r in filas(catalogo["facturas"], 300, 11):
            self.assertEqual(r["base_centimos"], sum(l["base_centimos"] for l in r["lineas"]))
            for l in r["lineas"]:
                bruto = l["cantidad"] * l["precio_centimos"]
                self.assertEqual(l["base_centimos"], bruto - contabilidad.redondear_centimos(bruto * l["descuento_pct"], 100))
                self.assertEqual(l["cuota_centimos"], contabilidad.redondear_centimos(l["base_centimos"] * l["iva_pct"], 100))
            self.assertEqual(r["iva_centimos"], sum(d["cuota_centimos"] for d in r["desglose_iva"]))
            self.assertEqual(r["total_centimos"], r["base_centimos"] + r["iva_centimos"])
            self.assertGreater(r["vencimiento"], r["fecha"])

    def test_validacion(self):
        for entrada in ({"cantidad": "0"}, {"cantidad": "x"}, {"semilla": "a"}, {"semilla": "-1"},
                        {"plantilla": "ninguna"}):
            self.assertEqual(self.client.get("/", params=entrada).status_code, 422)
        for formato in ("html", "pdf", "xml"):
            self.assertEqual(self.client.get("/descargar", params={"formato": formato}).status_code, 422)

    def test_muestra_grande_y_pequena(self):
        for cantidad in (1, 100000001):
            r = self.client.get("/", params={"cantidad": cantidad})
            self.assertEqual(len(r.context["muestra"]), min(cantidad, 5))
        self.assertEqual(contabilidad.euros(-123456), "-1.234,56\xa0€")

    def test_ayuda_de_plantillas(self):
        self.assertEqual(self.client.get("/ayuda/plantillas").status_code, 200)
        texto = self.client.get("/ayuda/plantillas/ejemplo.yaml").text
        r = self.client.post("/ayuda/plantillas", data={"clave": "ej", "texto": texto, "accion": "probar"})
        self.assertEqual(len(r.context["muestra"]), 5)
        roto = texto.replace("dias: 3", "dias: -3")
        r = self.client.post("/ayuda/plantillas", data={"clave": "ej", "texto": roto, "accion": "probar"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("Regla incumplida", r.context["error"])
        r = self.client.post("/ayuda/plantillas", data={"clave": "ej_guardada", "texto": texto, "accion": "guardar"},
                             follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.client.get("/", params={"plantilla": "ej_guardada"}).status_code, 200)

    def test_pdf_verificado(self):
        for clave in ("facturas", "contratos"):
            r = self.client.get("/documento.pdf", params={"plantilla": clave, "semilla": 3})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["x-verificacion"], "ok")
            self.assertTrue(r.content.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
