<h1 align="center">AXActitud · Generador de datos sintéticos</h1>

<p align="center">
  <strong>Prueba de concepto</strong> · Python y librerías de código abierto · todo en local · <strong>sin LLM</strong>
</p>

<p align="center">
  Genera datasets sintéticos a partir de <strong>definiciones de datos</strong> (YAML, JSON, CSV, Excel) o de <strong>documentos de ejemplo</strong> (PDF o fotos),<br>
  en el volumen, el formato y con la semilla que se indiquen.
</p>

![Generador de datos](docs/capturas/generador-facturas.png)

---

## Índice

1. [Qué problema resuelve](#1-qué-problema-resuelve)
2. [Inicio rápido](#2-inicio-rápido)
3. [Recorrido por la aplicación](#3-recorrido-por-la-aplicación)
4. [Los cuatro casos del enunciado](#4-los-cuatro-casos-del-enunciado)
5. [Cómo usar](#5-cómo-usar)
6. [Elección de librerías](#6-elección-de-librerías)
7. [Cómo está montado](#7-cómo-está-montado)
8. [Requisitos y cómo se cumplen](#8-requisitos-y-cómo-se-cumplen)
9. [Límites conocidos](#9-límites-conocidos)
10. [Preguntas frecuentes](#10-preguntas-frecuentes)
11. [Despliegue](#11-despliegue)
12. [Estructura del proyecto](#12-estructura-del-proyecto)

---

## 1. Qué problema resuelve

Los equipos de desarrollo y QA necesitan datos de prueba realistas **sin usar datos reales de clientes**. AXActitud los genera de dos formas:

| A partir de… | Genera… | Ejemplo |
|---|---|---|
| **Una definición de datos**: un esquema YAML/JSON o un CSV/Excel de ejemplo | Tablas en **CSV, JSON o SQL**, de mil a millones de registros | 10.000 clientes con id, nombre, dirección y póliza |
| **Un documento de ejemplo**: PDF o foto | **Réplicas en el mismo formato**, con el mismo aspecto y datos sintéticos | La factura de un proveedor o la foto de un ticket |

Restricciones del enunciado que cumple:

- ✅ Python y librerías de código abierto, ejecutadas en local.
- ✅ **Sin LLM** de ningún tipo. El único modelo es un OCR especializado (detecta y reconoce texto) que se ejecuta en CPU.
- ✅ Semilla para reproducir exactamente un lote, reglas de negocio y volúmenes de 1K a 100M+.

---

## 2. Inicio rápido

**Requisitos:** Python **3.12 o superior** (probado con 3.14 en Windows 11), Git y unos 700 MB para las dependencias.

<details open>
<summary><strong>Windows (PowerShell)</strong></summary>

```powershell
git clone https://github.com/raulmarcano/sintetiza.git
cd sintetiza
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
</details>

<details>
<summary><strong>Linux o macOS</strong></summary>

```bash
git clone https://github.com/raulmarcano/sintetiza.git
cd sintetiza
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

En Linux, OpenCV necesita las librerías del sistema `libgl1` y `libglib2.0-0` (por ejemplo, `sudo apt install libgl1 libglib2.0-0`).
</details>

Abre **http://127.0.0.1:8000**.

La app ya trae ejemplos ficticios en `datos/`, así que hay contenido desde el primer arranque:

| Carpeta | Qué contiene | Dónde se ve |
|---|---|---|
| `datos/plantillas/` | Plantillas *Pedidos de prueba* y *Pólizas de hogar* | Generador |
| `datos/muestras/` | Una factura PDF y una foto de ticket con los campos ya marcados | Alta → *Documentos dados de alta*: basta con pulsar *Generar* |
| `datos/muestras-ensayo/` | Facturas de proveedor ficticias (dos de configuración, una reservada, una versión 2, una escaneada y una de otro proveedor) con valores testigo escondidos | Para subirlas en Alta |
| `datos/demo/` | ZIP de réplicas ya generadas (PDF y PNG) con su informe de verificación | Resultado de ejemplo sin ejecutar nada |

Para regenerarlos o probar más cosas:

```bash
python herramientas/muestras_proveedor.py datos/muestras-ensayo   # facturas de proveedor ficticias
python herramientas/demo_alta.py                                   # recorre el alta de un PDF y de una foto sin interfaz
python herramientas/medir.py --millon                              # mide 10.000 y 1.000.000 de registros
```

---

## 3. Recorrido por la aplicación

La aplicación tiene cuatro pantallas.

### Generador
Eliges una plantilla (clientes, facturas, tickets, contratos o una propia), el número de registros y una semilla. Ves una muestra y la ficha de la plantilla (campos, versión y reglas de negocio), y descargas el lote en CSV, JSON, JSON Lines, SQL para SQLite, HTML imprimible o PDF. **Con la misma semilla se obtienen siempre los mismos datos**, y la muestra coincide con el inicio del lote.

![Generador con la plantilla de clientes](docs/capturas/generador-clientes.png)

En las plantillas documentales, la pestaña **Documento** enseña el primer registro maquetado, y **PDF verificado** abre su PDF, que se ha leído de vuelta y comprobado antes de servirse.

![Vista de documento de una factura](docs/capturas/generador-documento.png)

### Trabajos
Para volúmenes grandes. Lanza la generación en segundo plano con varios procesos y muestra el progreso y las métricas: registros por segundo, tamaño, RAM y CPU. Si se interrumpe, se reanuda donde se quedó, **sin perder ni duplicar registros**. Cada parte publicada lleva su recuento y su SHA-256.

![Lista de trabajos](docs/capturas/trabajos.png)

![Detalle de un trabajo de un millón de registros](docs/capturas/trabajo-detalle.png)

Cada trabajo deja un **`manifiesto.json`**, la ficha del lote. Recoge:
- la huella de la plantilla, la semilla y las particiones;
- las versiones de Python, NumPy y Faker;
- el checksum de cada archivo.

Con él se puede reproducir el lote exactamente y comprobar que ningún archivo se ha modificado.

### Alta
Dos formas de dar de alta un origen de datos:

- **Replicar un documento.** Subes un PDF o una foto. Marcas qué cajas son datos, y el tipo se propone solo: importe, fecha, NIF, código o texto, también en formatos como `USD$ 25.23` o `Fri 04/07/2017`. Las firmas y sellos se marcan dibujando un recuadro. Al guardar, la app enlaza las repeticiones del mismo valor y sustituye los QR por uno de prueba. Después generas N réplicas.
- **Crear una plantilla desde datos.** Subes un CSV, JSON o Excel de ejemplo (o un YAML con el esquema) y la app infiere la plantilla: tipos, rangos, frecuencias, secuencias, NIF y distribuciones.

![Pantalla de alta](docs/capturas/alta.png)

En el editor, las cajas azules son campos, las grises se eliminan y la roja es el QR que se sustituye:

![Editor de campos sobre una factura](docs/capturas/editor-factura.png)

### Cómo crear una plantilla
Guía con todos los tipos de campo, qué son los rangos, los pesos y las distribuciones, y cómo escribir reglas. Incluye un editor para **probar un YAML** con 5 registros de muestra antes de guardarlo y usarlo en el generador.

![Guía de plantillas](docs/capturas/ayuda-plantillas.png)

---

## 4. Los cuatro casos del enunciado

### Caso 1 · Facturas de proveedor → réplicas en el mismo formato

**Cómo:** *Alta → Replicar un documento*. Se marcan número, fecha, cliente, NIF y dirección, y se dibujan la firma y el sello. Al guardar, la app añade sola el QR y las repeticiones. Se generan N réplicas.

**Por debajo:**
1. pdfplumber lee las palabras con sus coordenadas.
2. OpenCV detecta el QR.
3. PyMuPDF construye una vez un **fondo saneado**: borra de verdad el contenido marcado y limpia metadatos, adjuntos, capas ocultas y revisiones anteriores.
4. Por cada registro se escriben los valores nuevos en las mismas cajas y se pone un QR de prueba.
5. Cada réplica se lee de vuelta, y se buscan en ella los valores originales por cinco canales.

![Factura original y réplica](docs/capturas/replica-factura.png)

**Por qué así:** reproduce el diseño del proveedor al píxel, porque solo se toca lo marcado. Borrar en lugar de tapar es la diferencia entre una réplica y una filtración: un texto tapado sigue en el archivo y sale al copiar y pegar.

**Alternativa:** *Generador → Facturas* usa el maquetador propio: facturas de varias líneas y páginas, con el IVA desglosado y verificadas al céntimo, aunque con un diseño genérico.

![Factura de dos páginas del maquetador propio](docs/capturas/factura-pdf.png)

### Caso 2 · Foto de un ticket → réplica con datos sintéticos

**Cómo:** *Alta → Replicar un documento* con la foto. Se marcan el comercio, la fecha, los identificadores, el subtotal y la propina, y el total se define como la fórmula `subtotal + propina`.

**Por debajo:**
1. RapidOCR detecta las líneas de texto.
2. OpenCV reconstruye el papel dentro de las cajas marcadas (*inpainting*).
3. Pillow escribe los valores nuevos con el color de la tinta y la fuente más parecida.
4. La imagen se guarda nueva, **sin EXIF ni GPS**.
5. El QR, si lo hay, se sustituye y se verifica.

![Ticket original y réplica](docs/capturas/replica-ticket.png)

**Por qué así:** el requisito es "mantener al máximo la imagen original". Tocar solo las cajas conserva el encuadre, la luz y el fondo.

### Caso 3 · 10.000 clientes con id, nombre, dirección y nº de póliza

**Cómo:** *Generador → Clientes → 10K* y descarga en CSV, JSON o SQL. Para millones, se usa *Trabajos*.

**Por debajo:** la plantilla `clientes.yaml` define cuatro campos:
- **ID:** secuencia `CLI-00000001`.
- **Nombre:** Faker es_ES.
- **Dirección:** código postal coherente con la provincia.
- **Póliza:** secuencia `POL-000000001`.

Los 10.000 registros se generan en unos 0,3 s.

**Por qué así:**
- Las secuencias son únicas por construcción.
- Faker da verosimilitud.
- NumPy y las semillas por partición dan velocidad y reproducibilidad.
- Un único registro para todos los formatos garantiza que CSV, JSON y SQL contienen lo mismo.

### Caso 4 · Contrato en PDF → 1.000 réplicas

**Cómo:** *Trabajos → Contratos → PDF (ZIP) → 1.000*. Si el contrato es un formulario de casillas fijas, también se puede replicar desde *Alta*, como una factura.

**Por debajo:** el motor genera partes coherentes, una cadena de valores que dependen unos de otros:
- género → tratamiento ("don"/"doña") → nombre → DNI válido;
- fechas encadenadas: firma → inicio → fin;
- renta anual calculada a partir de la mensual;
- importes en letras.

Jinja2 rellena el HTML con la concordancia ("la arrendataria") y PyMuPDF lo compone con el texto reajustado. Cada PDF se verifica antes de publicarse: referencia y "Página x de n" en cada página, y mismas identidades en cabecera, cláusulas y anexo. Tarda unos 0,13 s por contrato.

![Contrato remaquetado](docs/capturas/contrato-pdf.png)

**Por qué así:** si cambias un nombre por otro más largo en un texto justificado, el párrafo no se recoloca y el texto se solapa. Recomponer desde una plantilla resuelve la longitud, las tildes, el género y los anexos de una vez.

---

## 5. Cómo usar

**Antes de empezar**
1. Arranca la app y genera las facturas de ensayo (`herramientas/muestras_proveedor.py`).
2. **Calienta el OCR**: sube una foto cualquiera en *Alta*. La primera lectura tarda unos 20 s porque carga el modelo; las siguientes, unos 5 s.

| # | Paso | Qué enseñar | Mensaje |
|---|---|---|---|
| 1 | **Generador → Clientes → 10K** (2 min) | Muestra, descarga en CSV y SQL; cambiar la semilla y volver | *Los tres formatos salen del mismo registro. La misma semilla da los mismos datos.* |
| 2 | **Lanzar como trabajo → 1M, 7 procesos** (2 min) | Progreso, métricas, SHA-256, `manifiesto.json` | *Un millón en unos 10 s, por partes verificables y reanudables.* |
| 3 | **Alta → factura del proveedor** (4 min) | Marcar campos, dibujar la firma, guardar, generar 10 réplicas, abrir el informe | *No tapamos el dato: lo borramos y limpiamos lo que no se ve.* |
| 4 | **Alta → foto del ticket** (3 min) | Marcar campos, total como `subtotal + propina`, generar con OCR | *Solo se tocan las cajas marcadas. La foto nueva no lleva EXIF.* |
| 5 | **Contratos** (2 min) | *PDF verificado*; trabajo de 1.000 PDF | *Identidades coherentes, género, importes en letras y anexos.* |
| 6 | **Cómo crear una plantilla** (2 min) | Probar el ejemplo; romper una regla; inferir desde un CSV | *Configurable sin programar.* |

---

## 6. Elección de librerías

### Qué hace cada una, cómo funciona y por qué la elegimos

| Librería | Para qué | Cómo funciona por dentro |
|---|---|---|
| **pdfplumber** | Leer PDF digitales | Construida sobre pdfminer.six: interpreta las instrucciones de dibujo de cada página y devuelve cada carácter con su posición, fuente y tamaño, agrupados en palabras con coordenadas. La geometría distingue, por ejemplo, el precio unitario del total aunque tengan el mismo formato. También es el lector de comprobación, porque no comparte código con quien escribe los PDF. |
| **PyMuPDF** | Borrar, limpiar y escribir PDF | Interfaz en Python de MuPDF, un motor escrito en C. `apply_redactions` elimina de verdad el texto, los píxeles de imagen y los trazos de la zona marcada; `scrub` quita metadatos, XMP, anotaciones, formularios, adjuntos, marcadores, JavaScript y texto oculto; el archivo se guarda nuevo, sin revisiones anteriores. Escribe los valores midiendo su anchura y compone las facturas y, con `Story`, los contratos en HTML. *Licencia AGPL o comercial.* |
| **RapidOCR + ONNX Runtime** | Leer imágenes y escaneos | Ejecuta en CPU los modelos PP-OCR de PaddleOCR exportados a ONNX. Un modelo detecta las líneas de texto y otro reconoce sus caracteres. Devuelve texto, polígono y confianza. Es un modelo especializado, no un LLM. Los modelos vienen dentro del paquete. |
| **OpenCV** | QR e *inpainting* | `QRCodeDetector` localiza y decodifica los QR; se prueban dos detectores y varias escalas. `inpaint` (TELEA) rellena la zona del dato propagando hacia dentro los píxeles de alrededor. |
| **Pillow** | Escribir en la imagen | Guarda la foto como un PNG nuevo, sin EXIF ni GPS. Escribe el valor con el color de la tinta original y la fuente (proporcional o monoespaciada) cuyo ancho más se parece al original. |
| **NumPy** | Generar valores en bloque | Genera columnas enteras de una vez, con rangos, pesos y distribuciones (uniforme o lognormal). Cada campo de cada bloque tiene su propio generador (PCG64), con la semilla derivada de la maestra mediante `SeedSequence`. Por eso el resultado no depende del número de procesos. |
| **Faker (es_ES)** | Identidades verosímiles | Nombres, apellidos, calles y empresas en español, con una instancia por bloque y campo y su propia semilla. Los códigos postales se generan coherentes con la provincia. |
| **pandas** | Inferir esquemas y comprobar reglas | Deduce de un CSV, JSON o Excel el tipo, el rango, las categorías con su frecuencia y los códigos secuenciales; ajusta una lognormal si los importes son asimétricos. Evalúa las reglas de negocio sobre cada bloque con `DataFrame.eval`. |
| **Pydantic + PyYAML** | Validar plantillas | PyYAML lee con `safe_load`, sin ejecutar código. Pydantic valida cada tipo de campo con sus parámetros y comprueba que solo use campos anteriores. |
| **Babel** | Formato español | Formatea importes y fechas con los datos regionales de CLDR (`72,42 €`, `5 de marzo de 2025`) y lee los importes de vuelta. |
| **python-stdnum** | Identificadores válidos | Calcula y valida la letra de control de DNI y CIF. |
| **num2words** | Importes en letras | Con reglas propias para la apócope: "veintiún mil", no "veintiuno mil". |
| **pypdf** y **pypdfium2** | Verificación independiente | pypdf (solo Python) inspecciona la estructura: metadatos, adjuntos, formularios y objetos. pypdfium2 renderiza las páginas con PDFium, el motor de Chrome, para leer el QR o pasar el OCR. |
| **FastAPI, Jinja2, Uvicorn** | Frontal | Cada pantalla es una función Python. El HTML se genera en el servidor; solo el editor usa algo de JavaScript. |
| **SQLite, multiprocessing, hashlib** | Trabajos grandes | Biblioteca estándar. Las particiones se reparten entre procesos y cada parte terminada se registra con su recuento y su SHA-256. |

### Descartes

- **LLM** (ChatGPT, Llama, Ollama…): prohibidos por el enunciado, y tampoco hacen falta.
- **PaddleOCR completo**: depende de PaddlePaddle, que no tiene versión para nuestro Python en Windows. RapidOCR usa los mismos modelos sobre ONNX Runtime, sin esa dependencia.
- **WeasyPrint**: en Windows necesita las librerías de GTK. El motor HTML de PyMuPDF cubre lo necesario.
- **scikit-learn**: no hace falta para rangos, frecuencias y lognormales. Sería el siguiente paso para distribuciones multimodales o correlaciones entre columnas.
- **Presidio + spaCy** (datos personales en texto libre) y **LaMa** (*inpainting* con redes neuronales): siguiente paso si hay que automatizar la detección o si el fondo de las fotos es complejo.

### Cómo elige la app la librería en cada caso

| Situación | Librería |
|---|---|
| PDF con texto digital | pdfplumber |
| Página sin texto (escaneo) o imagen | Render de la página + RapidOCR |
| Códigos QR | OpenCV |
| Salida tabular (CSV, JSON, SQL) | Un único motor de datos y un escritor por formato |
| Facturas y contratos de diseño propio | PyMuPDF (facturas dibujadas; contratos en HTML con `Story`) |
| Réplica de un PDF de ejemplo | Borrado real y limpieza con PyMuPDF, valores nuevos en las mismas cajas |
| Réplica de una imagen de ejemplo | *Inpainting* con OpenCV, texto con Pillow, PNG nuevo sin EXIF |
| Comprobación de cualquier salida | Librerías distintas de las que la generaron: pdfplumber y pypdf para leer, pypdfium2 para renderizar, OpenCV para el QR, OCR para las imágenes |

Así, una factura digital no carga el modelo de OCR, y el OCR solo se usa cuando de verdad no hay texto.

---

## 7. Cómo está montado

```
 Plantilla YAML / CSV de ejemplo ──┐                                   ┌─▶ CSV · JSON · SQL
                                   ├─▶ Esquema ──▶ Motor por bloques ──┼─▶ PDF (facturas, contratos)
 Documento PDF / foto ─▶ lectura ──┘   Pydantic     NumPy + Faker      └─▶ Réplica PDF / PNG
   pdfplumber · OCR · QR               reglas            │
                                                         └─▶ Verificación independiente + manifiesto
```

- **Esquema:** cada plantilla es un YAML validado con Pydantic. Define los campos, sus tipos, sus relaciones (campos calculados, fechas relativas, totales de líneas) y las reglas.
- **Motor por bloques:**
  - Genera por particiones de 10.000 filas.
  - Cada partición y cada campo tienen su propia semilla derivada de la maestra con `SeedSequence`, así que el resultado no depende de cuántos procesos trabajen y la vista previa coincide con el inicio del lote.
  - Cada bloque se valida entero antes de escribirse: límites, fechas, relaciones, desbordamientos y reglas.
- **Cálculo y formato separados:** los importes se guardan como enteros en céntimos y solo se formatean al escribir el documento. El redondeo forma parte de la plantilla: dos líneas de 0,03 € al 21 % dan 0,02 € de IVA redondeando por línea y 0,01 € redondeando la base agrupada.
- **Salidas:** un mismo registro alimenta todos los formatos. En SQL, las líneas de factura van en una tabla hija con clave externa.
- **Réplicas con el formato del original:** cada valor nuevo conserva la forma del original: prefijo y separadores de los importes, orden de la fecha y día de la semana, letras por letras y cifras por cifras en los códigos.
- **Trabajos en segundo plano:**
  - El estado se guarda en SQLite.
  - Cada parte se escribe en un archivo temporal y se publica al terminar con su recuento y su SHA-256.
  - Al reanudar, se omite lo ya publicado e íntegro.
- **Verificación:**
  - Cada PDF se lee de vuelta y se compara con su registro: importes, líneas, paginación y QR.
  - En las réplicas se buscan los valores originales por cinco canales: bytes del archivo, objetos internos, texto (incluido el invisible), revisiones anteriores y render + OCR. Cualquier hallazgo marca el documento para revisión.
  - Las muestras de ensayo esconden *testigos* en metadatos, XMP, capa OCR, formulario, anotación, adjunto, marcador, enlace, JavaScript y revisión anterior. El inspector los encuentra todos en el original y ninguno en las réplicas.
- **Pruebas:** 19 pruebas automáticas (`tests/`). Cubren, entre otras cosas:
  - 3 × 19,95 € = 72,42 €;
  - el redondeo por línea frente a la base agrupada;
  - 10.000 IDs y pólizas únicos;
  - la equivalencia CSV/JSON/SQL;
  - la interrupción y reanudación sin pérdidas ni duplicados;
  - la inferencia de esquemas;
  - la guía de plantillas;
  - réplicas sin datos del original.

### Rendimiento medido

Medido en Windows 11, con un Intel de 14 núcleos, 31 GB de RAM y Python 3.14. Los datos están en [`evidencias/escala.json`](evidencias/escala.json).

| Caso | Tiempo | Bytes por registro | Estimación para 100 M |
|---|---|---|---|
| 10.000 clientes en CSV, 1 proceso | 0,26 s | 113 | — |
| 1 millón de clientes en CSV, 7 procesos | 10,3 s (≈97.000/s); reanudar tras un corte, 4,9 s | 113 | ≈11 GB · ≈17 min |
| 1 millón de facturas con líneas en JSON Lines, 7 procesos | 34 s (≈29.000/s) | 3.001 | ≈300 GB · ≈1 h |
| Facturas PDF verificadas | ≈0,3 s por documento | ≈30 KB | — |
| Contratos PDF verificados | ≈0,13 s por documento | — | — |

> Las cifras de 100 M son extrapolaciones, no ejecuciones reales. En PDF, la parte cara es la verificación: para lotes muy grandes conviene verificar una muestra.

---

## 8. Requisitos y cómo se cumplen

| Requisito | Cómo | Estado |
|---|---|---|
| Procesar imágenes y PDF | pdfplumber, RapidOCR, OpenCV | ✅ |
| Esquemas JSON/YAML | Pydantic + PyYAML; guía y editor en la app | ✅ |
| Extraer información relevante | Cajas con tipo propuesto; el operador confirma | ✅ marcado asistido |
| Respetar estructura, formato y patrones | Faker, NIF válidos, formato del original en las réplicas | ✅ |
| Volumen 1K / 1M / 100M+ | Particiones y trabajos con reanudación | ✅ 1M medido · 100M estimado |
| CSV, JSON, SQL o el formato original | Exportador común; réplicas en PDF y PNG | ✅ |
| Tipos, rangos y distribuciones | Rangos, pesos, uniforme/lognormal, rangos según otro campo | ✅ |
| Interfaz sencilla: volumen, formato y semilla | Cuatro pantallas | ✅ |
| Reglas de negocio | Campos calculados, `reglas:`, fórmulas en las réplicas | ✅ |
| Python y código abierto, sin LLM | Todo en local; OCR especializado en ONNX | ✅ |

---

## 9. Límites conocidos

- **Muestras ficticias.** Las facturas de proveedor de ensayo las genera la propia herramienta. Con documentos reales hay que repetir el alta y la verificación.
- **La réplica no regenera la tabla de líneas.** El número de filas lo fija el original; si se cambian importes, hay que marcar también las líneas o usar fórmulas. Las facturas con un número variable de líneas las genera el maquetador propio.
- **Fotos:**
  - El OCR comete errores pequeños (lee "USDS" por "USD$") y la réplica los arrastra.
  - El texto se dibuja recto, sin seguir la perspectiva.
  - Un valor nuevo puede rozar la línea vecina.
- **Contratos de texto corrido:** se usa una plantilla HTML, que hay que escribir una vez por modelo de contrato. La incluida es de demostración.
- **En PDF, un nombre de varias palabras repetido en otra parte no se enlaza solo**; en las imágenes sí. Es una mejora pendiente.
- **El QR de prueba no es VERI\*FACTU ni TicketBAI.** Sería una integración aparte.
- **100M+ está estimado, no ejecutado.**
- **No encontrar los valores conocidos no demuestra anonimato universal**; demuestra que los canales probados no los conservan.

---

## 10. Preguntas frecuentes

<details>
<summary><strong>¿Por qué un editor si ya hay OCR?</strong></summary>

El OCR lee "72,42". El operador decide si es un total o un precio, y qué regla de cálculo debe cumplir. El editor convierte esa decisión en una plantilla reutilizable.
</details>

<details>
<summary><strong>¿Por qué tantas librerías?</strong></summary>

Cada soporte (PDF digital, escaneo, foto, tabla) necesita una herramienta distinta. El motor de datos es uno solo y solo se cargan las piezas necesarias: una factura digital no carga el OCR.
</details>

<details>
<summary><strong>¿Cómo sé que no se filtra el dato original?</strong></summary>

Borrado real en lugar de tapar, limpieza de la estructura interna del PDF y búsqueda automática del valor original por cinco canales en cada réplica. Cualquier hallazgo marca el documento para revisión.
</details>

<details>
<summary><strong>¿Se pueden repetir los datos?</strong></summary>

Sí. La misma plantilla, la misma semilla y las mismas versiones de librerías dan los mismos datos con cualquier número de procesos, y el manifiesto lo deja registrado.
</details>

<details>
<summary><strong>¿Qué son los rangos, los pesos y las distribuciones?</strong></summary>

- **Rango** (`min`/`max`): los límites del valor.
- **Pesos**: cuántas veces sale cada opción respecto a las demás; `[6, 3, 1]` ≈ 60 %, 30 % y 10 %.
- **Distribución**: cómo se reparten los valores dentro del rango. Con *uniforme*, todos son igual de probables; con *lognormal*, salen muchos pequeños y pocos grandes, como en los importes reales.
</details>

<details>
<summary><strong>¿Por qué no se promete ya 100M?</strong></summary>

La arquitectura por bloques está probada hasta 1M con reanudación. Para 100M hay que acordar el espacio en disco (≈11 GB para clientes en CSV) y ejecutarlo en el equipo de destino.
</details>

---

## 11. Despliegue

### En un equipo o servidor
La aplicación se ejecuta en local: no usa servicios en la nube ni llama a APIs externas.
- Funciona en un entorno virtual con las dependencias fijadas en `requirements.txt`.
- Los trabajos grandes son procesos independientes del servidor web y siguen corriendo aunque se cierre el navegador.
- Todo lo generado (muestras subidas, plantillas propias, lotes y estado de los trabajos) se guarda en `datos/`. Para usar otra carpeta, define `AXActitud_DATOS`.

Para usarla entre varias personas, arráncala escuchando en todas las interfaces:

```bash
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

> ⚠️ **La app no tiene autenticación.** Si se publica fuera del equipo local, ponla detrás de un proxy con acceso restringido (VPN, SSO o contraseña), sobre todo si se van a subir documentos reales. Por la misma razón, lo que se sube desde la app a `datos/` no entra en el repositorio: solo se publican los ejemplos ficticios que se listan en `.gitignore`.

---

## 12. Estructura del proyecto

```
app/
  main.py              Rutas del generador y de los trabajos (FastAPI)
  alta.py              Rutas de alta, del editor y de la guía de plantillas
  esquema.py           Modelos Pydantic: tipos de campo, plantilla, solicitud
  motor.py             Generación por bloques (NumPy + Faker), validación y manifiesto
  contabilidad.py      Céntimos, redondeo, formato con Babel e importes en letras
  exportar.py          CSV, JSON, JSON Lines, SQL y HTML
  trabajos.py          Trabajos en segundo plano: SQLite, particiones, SHA-256, reanudación
  render_pdf.py        Maquetador de facturas y composición HTML → PDF (PyMuPDF)
  documentos.py        Genera y verifica cada PDF antes de publicarlo
  extraccion.py        Lectura de PDF y plantillas de extracción (pdfplumber)
  verificar.py         Controles independientes (pdfplumber, pypdf, pypdfium2, OpenCV)
  replica.py           Réplica de documentos de ejemplo (PDF e imagen)
  saneado.py           Borrado real, limpieza e inspección de testigos
  inferencia.py        Inferencia de tipos y de esquemas (pandas)
  formato_original.py  Escribir valores con la forma del original
  plantillas/          Plantillas integradas: clientes, facturas, tickets, contratos
  templates/ static/   Pantallas (Jinja2) y estilos
herramientas/
  muestras_proveedor.py  Facturas de proveedor ficticias con testigos ocultos
  demo_alta.py           Recorrido del alta sin interfaz
  medir.py               Medición de rendimiento → evidencias/escala.json
  capturas.py            Regenera las capturas de este README
tests/                 Pruebas automáticas (unittest)
docs/capturas/         Capturas de pantalla
```
