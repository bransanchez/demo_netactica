# Almacenamiento de capturas de red

`case_executions` contiene una fila por ejecución. `single_execution_uuid` identifica la fila y permite repetir la ingesta con un `UPSERT`. La fila registra el resultado, el itinerario disponible, las fechas UTC, la fecha de inserción inicial, el error redactado y dos columnas JSONB. El esquema crea índices por resultado y fecha de inserción.

| Columna | Uso |
| --- | --- |
| `network_summary` | Indicadores calculados sobre las peticiones retenidas. Se incluye en el listado para abrir el resumen sin descargar los cuerpos. |
| `network_capture` | Peticiones, datos de diagnóstico y eventos del navegador después de filtrar y redactar. El visor la consulta al entrar al detalle. |

El colector sigue publicando por SSE para el panel en vivo. Al finalizar Aéreos u Hoteles, incluidos los fallos de inicio de Chrome, el runner prepara la captura, escribe un respaldo `.json.gz` filtrado y la inserta en PostgreSQL. Los videos quedan en el directorio de grabaciones. Un fallo de escritura del respaldo o de PostgreSQL se informa en el panel.

## Filtro

- Se conservan peticiones Document, XHR y Fetch de `netactica.com` y sus subdominios. Se retienen metadatos de fallos equivalentes de terceros para diagnosticar dependencias externas.
- Se descartan recursos estáticos, plantillas, analítica, keep-alive y otros tipos ruidosos. De los documentos se extrae texto sin etiquetas, hasta 3000 caracteres. Los cuerpos de XHR y Fetch se limitan a 10000 caracteres por campo. Se excluyen binarios, cuerpos marcados como base64 y tipos MIME de imágenes, fuentes y multimedia.
- La redacción recorre JSON, formularios y texto. Aplica una lista de headers de diagnóstico y sustituye valores de parámetros de URL, credenciales, tokens, cookies, tarjetas, CVV, últimos cuatro dígitos y patrones de correo, teléfono y documento. Las reglas cubren formatos reconocibles. Los campos de texto libre pueden requerir ampliar patrones según el formato de origen.
- Se conservan mensajes de consola, navegaciones y metadatos de WebSocket y frames cuando llegan en la captura. El runner recoge navegaciones de Chrome y detecta frames a partir de la navegación de subframes. Los respaldos que ya existan se pueden abrir localmente con su contenido original.

El resumen calcula tiempos con inicio y fin del caso cuando están disponibles. Los tiempos por petición usan los datos de Chrome o Amatista. El P95 usa rango más cercano. El instante del primer error es relativo al origen temporal de las peticiones y queda en `null` si faltan marcas. Los marcadores de página se buscan sobre el texto retenido.

## API de Flask

| Método y ruta | Respuesta |
| --- | --- |
| `POST /api/executions` | Valida, filtra, redacta y guarda la ejecución. Devuelve `id` y `single_execution_uuid` con HTTP 200. |
| `GET /api/executions?limit=50&offset=0` | Devuelve `executions` con metadatos y `network_summary`. Máximo 200 por consulta. |
| `GET /api/executions/<uuid>` | Devuelve la fila con ambos JSONB y `error_detail`. |
| `GET /api/executions/<uuid>/network` | Devuelve `network_capture` y `network_summary`. |

Ejemplo de ingesta desde PowerShell:

```powershell
$ejecucion = @{
    single_execution_uuid = [guid]::NewGuid().ToString()
    caso = 'Prueba de historial'
    resultado = 'PASSED'
    inicio_utc = '2026-01-02T10:00:00Z'
    fin_utc = '2026-01-02T10:00:01Z'
    network_capture = @{
        requests = @(@{
            url = 'https://qa.netactica.com/api/reservas'
            method = 'GET'
            type = 'Fetch'
            status = 200
            time_ms = 150
        })
    }
}
$guardada = Invoke-RestMethod -Method Post -Uri http://localhost:5000/api/executions -ContentType application/json -Body ($ejecucion | ConvertTo-Json -Depth 15)
Invoke-RestMethod "http://localhost:5000/api/executions/$($guardada.single_execution_uuid)/network"
```

El UUID es opcional en la ingesta. Envíalo en cada reintento de la misma ejecución. `itinerario` y `error_detail` son opcionales. Para fechas, usa ISO 8601 con zona horaria. La API devuelve HTTP 400 para datos inválidos, 413 para ingestas mayores de 32 MiB, 404 para UUID desconocidos y 503 si PostgreSQL está indisponible o el esquema requiere revisión. El visor accede solo a Flask. La API está pensada para la red de preproducción de confianza y no incorpora autenticación propia.
