# Implementación del historial de ejecuciones de Netactica

## 1. Punto de partida y objetivo

El proyecto ejecutaba los flujos de Aéreos y Hoteles con Python, Selenium y Chrome. El colector de red leía los eventos de Chrome DevTools Protocol (CDP) y el panel Flask mostraba la actividad mientras corría el caso. El equipo necesitaba conservar ese diagnóstico para revisarlo después, reducir el tamaño de las capturas y evitar que los datos de pago y las credenciales llegaran al historial.

Revisé la estructura del repositorio y creé la rama `feature/postgres-network-logs`. En esta copia no encontré el visor `visor_capturas.html` ni una exportación `.json.gz` de ejemplo. Creé el visor con lectura de archivos locales y usé una captura sintética para las pruebas.

## 2. Cómo viajan los datos

```mermaid
flowchart LR
    A[Selenium ejecuta el caso] --> B[Colector de Chrome]
    B --> C[Panel en vivo vía SSE]
    B --> D[Preparación al finalizar el caso]
    D --> E[Filtrado y redacción]
    E --> F[Resumen y captura técnica]
    F --> G[PostgreSQL]
    F --> H[Respaldo JSON comprimido]
    G --> I[API de Flask]
    I --> J[Visor de historial]
    H --> J
```

Los eventos en vivo siguen llegando al panel mediante SSE. Al finalizar el caso, el runner añade el nombre del flujo, el resultado, el UUID, las marcas de inicio y fin, el itinerario disponible y el error si lo hubo. La captura recoge las peticiones de Chrome y conserva información de consola, navegaciones y WebSocket según los eventos disponibles. Si Chrome falla al iniciar, el sistema puede registrar un caso `FAILED` con una captura vacía.

El itinerario de Aéreos se lee de la confirmación de pago. Su registro en el historial sucede antes de cualquier cancelación. Las grabaciones de pantalla siguen en el directorio de grabaciones y PostgreSQL recibe solo la información de diagnóstico de la ejecución.

## 3. Filtrado, redacción y cálculo de indicadores

[`network_filter.py`](../network_filter.py) conserva principalmente peticiones Document, XHR y Fetch de `netactica.com` y sus subdominios. De los fallos de terceros conserva metadatos útiles para identificar la dependencia. Descarta recursos estáticos, imágenes, fuentes, scripts, plantillas, analítica y tráfico keep-alive. Acota el texto de cada documento a 3000 caracteres y los cuerpos de XHR y Fetch a 10000 caracteres por campo. También elimina cuerpos binarios y marcados como base64.

Antes de guardar, el filtro redacta los valores de parámetros de URL y reconoce formatos comunes de tarjeta, CVV, credenciales, cookies, tokens, correos, teléfonos y documentos. Los headers se limitan a una lista de campos de diagnóstico. Los mensajes de consola y los textos libres pueden recibir formatos nuevos que requieran ampliar estas reglas.

| Dato | Qué contiene | Cuándo se usa |
| --- | --- | --- |
| `network_summary` | Duración total, recuentos, errores por origen, P95, peticiones más lentas, señales de página e información de consola. | Al listar ejecuciones y abrir el resumen. |
| `network_capture` | Peticiones retenidas, headers, cuerpos recortados, timing, consola y navegaciones. | Al abrir el detalle técnico. |

La duración total es la diferencia entre el inicio y el fin del caso. El P95 y los tiempos individuales se calculan con las peticiones capturadas. Una ejecución puede terminar como `PASSED` y aun así registrar errores de red o de consola durante el recorrido.

## 4. PostgreSQL y respaldo

[`docker-compose.yml`](../docker-compose.yml) añade el servicio `postgres` con volumen persistente y control de salud. La imagen se configura con `POSTGRES_IMAGE` y el valor por defecto es `postgres:14`. En el entorno de verificación, esa imagen ejecutó PostgreSQL 14.25. Desde Docker, Flask se conecta al host `postgres`. Una aplicación ejecutada en Windows usa `DATABASE_URL`, normalmente con `localhost:5432`. Las variables se documentan en [`.env.example`](../.env.example) y Git excluye `.env`.

[`db/schema.sql`](../db/schema.sql) crea `case_executions` al inicializar el volumen. Cada fila guarda el resultado, el itinerario, las fechas UTC, la información del fallo y las dos columnas JSONB. El UUID tiene una restricción de unicidad. [`db.py`](../db.py) usa ese UUID para actualizar la misma fila cuando se reenvía una ejecución.

[`execution_logs.py`](../execution_logs.py) prepara una sola captura filtrada para la base de datos y para el respaldo `captures/<uuid>.json.gz`. Si PostgreSQL está caído, el runner aún puede escribir el respaldo y registrar el fallo de conexión en el panel. El módulo [`execution_api.py`](../execution_api.py) devuelve HTTP 503 cuando el historial no está disponible.

## 5. API y visor

| Método y ruta | Uso |
| --- | --- |
| `POST /api/executions` | Valida, filtra, redacta y guarda una ejecución enviada desde un sistema como Amatista. |
| `GET /api/executions` | Lista ejecuciones de forma paginada e incluye sus indicadores. |
| `GET /api/executions/<uuid>` | Consulta la fila completa. |
| `GET /api/executions/<uuid>/network` | Entrega el resumen y la captura filtrada del caso. |

El panel enlaza a **Historial de capturas** en `/visor`. Al seleccionar una ejecución, el visor muestra su resumen. **Detalle técnico** consulta la captura y permite filtrar por URL, método, tipo o errores. Cada petición se puede abrir para revisar headers, cuerpos y timing. El detalle también muestra secciones de consola y navegación.

El navegador consulta Flask y las credenciales de PostgreSQL permanecen en el backend. Si el historial no responde, se puede arrastrar un `.json.gz` o `.json` a la vista. También se puede abrir [`visor_capturas.html`](../visor_capturas.html) directamente desde el disco. Los archivos locales se leen en el navegador y muestran el contenido que ya traen.

## 6. Corrección después de la primera ejecución de Aéreos

El usuario detectó una ejecución `PASSED` cuyo itinerario figuraba como `[REDACTADO]` y cuya duración total aparecía como `—`. Los tiempos por petición sí se veían. El filtro de números confundía el itinerario con un dato sensible y ocultaba parte de las fechas ISO 8601 que contenían segundos fraccionarios. Con las fechas incompletas, el resumen no podía calcular la duración total.

- [`network_filter.py`](../network_filter.py) valida las fechas como datos estructurados y conserva las referencias de 5 a 12 dígitos en el campo dedicado al itinerario. La redacción de números en texto libre, cuerpos, consola y URLs sigue aplicándose.
- [`execution_logs.py`](../execution_logs.py) calcula la duración total con las marcas de inicio y fin antes de guardar. La referencia guardada se toma del resultado del filtro.
- [`db.py`](../db.py) usa las columnas de fecha de PostgreSQL para reconstruir la duración ausente de las ejecuciones anteriores al consultarlas. Basta con actualizar la aplicación para ver la duración de una fila que conserve ambas fechas.

Si una fila ya guarda el itinerario como `[REDACTADO]`, ese campo ya no contiene la referencia original. La verificación de la corrección se hizo con datos sintéticos y no requirió iniciar una compra ni cancelar una reserva.

## 7. Cómo levantarlo y consultar los registros

Abre PowerShell en la raíz del repositorio. Si ya existe `.env`, conserva sus valores y agrega las variables de PostgreSQL del archivo de ejemplo. Configura las variables de Netactica solo si vas a ejecutar Aéreos o Hoteles.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --wait postgres
docker compose up -d --build netactica-demo
```

Abre [el historial](http://localhost:5000/visor). Si ya tenías Flask abierto y Selenium retuvo una sesión para cancelar un itinerario, aplica la reconstrucción cuando termines de usar esa sesión. Puedes consultar la tabla directamente con `psql` desde el contenedor.

```powershell
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
SELECT id, caso, resultado, itinerario, inicio_utc, fin_utc,
       network_summary->>'total_requests' AS peticiones
FROM case_executions
ORDER BY captured_at_utc DESC
LIMIT 10;
```

El [README](../README.md) explica cómo aplicar el esquema a un volumen que ya existía. El [contrato de la API](postgres_network_logs.md) incluye un ejemplo completo de envío desde PowerShell.

## 8. Qué se comprobó

Ejecuté [`scripts/test_db_network.py`](../scripts/test_db_network.py) con PostgreSQL y Chrome en contenedores de prueba.

- La captura sintética quedó aproximadamente un 93 % más pequeña. Se comprobó que la tarjeta, el CVV, el correo y los tokens de prueba quedaran fuera del JSON filtrado.
- PostgreSQL creó la tabla y los endpoints devolvieron los indicadores y el detalle por UUID. Reenviar el UUID actualizó la misma fila.
- Chrome abrió **Resumen** y **Detalle técnico**. También abrió un `.json.gz` desde el visor servido con la API caída y desde un archivo HTML local.
- Los fallos simulados al iniciar Chrome quedaron registrados para Aéreos y Hoteles en la base y en el respaldo.
- La regresión cubrió el itinerario numérico, las fechas con microsegundos y la recuperación de la duración de una fila antigua a partir de sus columnas de fecha.

Ejecuta este comando para repetir las pruebas con el servicio actualizado.

```powershell
docker compose exec -T netactica-demo python scripts/test_db_network.py --browser
```

Los recorridos completos de reserva y pago en preproducción quedaron fuera de esta verificación automatizada.

## 9. Archivos modificados y creados

| Archivos | Cambio |
| --- | --- |
| `docker-compose.yml`, `db/schema.sql`, `.env.example`, `requirements.txt` | Servicio PostgreSQL, esquema, variables de conexión y dependencias de Python. |
| `network.py`, `runner.py`, `network_filter.py`, `execution_logs.py` | Captura de Chrome, integración en ambos flujos, filtrado, cálculo de indicadores y respaldo. |
| `db.py`, `execution_api.py`, `app.py` | Acceso a la tabla, ingesta, consultas y ruta del visor. |
| `visor_capturas.html`, `templates/index.html` | Visor de resumen y detalle, apertura local y acceso desde el panel. |
| `.gitignore`, `.dockerignore` | Exclusión de respaldos locales y archivos de entorno según corresponda. |
| `scripts/test_db_network.py`, `README.md`, `docs/postgres_network_logs.md` | Pruebas reproducibles, instrucciones y contrato técnico. |
