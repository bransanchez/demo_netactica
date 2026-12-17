# Demo Netactica

El panel en vivo ejecuta los flujos de Aéreos y Hoteles con Selenium. El historial en `/visor` muestra los indicadores de cada ejecución y permite abrir su detalle técnico filtrado.

## Ejecutar con Docker en Windows

Desde PowerShell, prepara el archivo de entorno. Si ya tienes un `.env`, agrega las variables de PostgreSQL de [`.env.example`](.env.example) y conserva tus valores de Netactica.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d postgres
docker compose up -d --build netactica-demo
docker compose ps
```

Abre [el panel en vivo](http://localhost:5000) o [el historial de capturas](http://localhost:5000/visor). Aéreos se inicia desde el panel o con `POST /run`, y Hoteles con `POST /run_hotel`. Configura `NETA_USER`, `NETA_PASS` y `NETA_SUCURSAL` en `.env` antes de ejecutar los flujos de preproducción.

Cada búsqueda de Aéreos u Hoteles elige al azar una fecha de inicio dentro de los 30 días a partir de hoy más tres meses calendario. La vuelta del vuelo o la salida del hotel se programa para el día siguiente.

Solo necesitas Docker Desktop con contenedores Linux. Compose publica PostgreSQL en el puerto 5432 y crea el esquema al inicializar el volumen. Si reutilizas un volumen donde falta el esquema, aplícalo desde el contenedor:

```powershell
docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /docker-entrypoint-initdb.d/schema.sql'
```

## Configuración

| Variable | Uso |
| --- | --- |
| `POSTGRES_IMAGE` | Imagen de Compose. El valor por defecto es `postgres:14`. Para fijar la versión objetivo 14.25, usa la imagen publicada por tu empresa, por ejemplo `registry.empresa.example/postgres:14.25`. |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Usuario, contraseña y base de datos del contenedor. Cambia los valores de ejemplo para el entorno del equipo. |
| `DATABASE_URL` | URL de conexión para Python ejecutado en Windows. Desde el host apunta a `localhost:5432`. |
| `DATABASE_URL_DOCKER` | URL opcional para el servicio Flask en Docker. Dentro de Compose el host de PostgreSQL es `postgres`. Por defecto Flask usa las variables del contenedor. |
| `NETWORK_API_ORIGINS` | Orígenes exactos, separados por comas, cuando otro sitio consume la API. El visor servido por Flask usa el mismo origen. |

Git excluye el archivo `.env`. Si ejecutas Flask con un Python ya instalado en Windows, usa `py -m pip install -r requirements.txt` y `py app.py`. PostgreSQL sigue ejecutándose en Docker.

## Probar guardado, consulta y visor

```powershell
docker compose exec -T netactica-demo python scripts/test_db_network.py
$lista = Invoke-RestMethod http://localhost:5000/api/executions
$uuid = $lista.executions[0].single_execution_uuid
$lista.executions[0].network_summary
Invoke-RestMethod "http://localhost:5000/api/executions/$uuid/network"
```

El script genera una captura `.json.gz` sintética, comprueba el recorte y la redacción e inserta una ejecución de prueba. También consulta los endpoints de listado y detalle, verifica el reintento con el mismo UUID y simula un fallo de inicio de Chrome en ambos runners. Para probar los botones del visor y la apertura local en Chrome:

```powershell
docker compose exec -T netactica-demo python scripts/test_db_network.py --browser
```

Abre un caso en el historial para ver duración, peticiones, errores, páginas con texto y las peticiones más lentas. **Detalle técnico** carga la captura de ese caso, con filtros, headers, cuerpos, timing, consola y navegaciones. **Resumen** vuelve a los indicadores. En ambos flujos Selenium se escribe un respaldo en `captures/<uuid>.json.gz`. Si el historial no está disponible, abre `visor_capturas.html` en Chrome o Edge y arrastra el archivo. La lectura local se hace en el navegador.

Consulta el [diseño y contrato de la API](docs/postgres_network_logs.md).
