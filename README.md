# Oldscoins Bridge Lab v0.1.0

Laboratorio independiente de Oldscoins.com para evaluar extracción de datos, disponibilidad y diagnóstico de conectividad. No necesita WooCommerce, Stripe, credenciales de eBay ni servicios de pago. Python 3.12 / FastAPI / HTTPX / BeautifulSoup / SQLite. Interfaz web en inglés, documentación en español.

## 1. GitHub → Railway

1. Descomprimí el ZIP. Creá un repositorio privado `oldscoins-bridge-lab` en GitHub. Subí **el contenido de la carpeta** (incluidos `.github`, `.gitignore`, etc.), de modo que `Dockerfile` esté en la raíz del repositorio.
2. En Railway, creá un servicio desde ese repositorio y la rama `main`. Railway detecta el Dockerfile automáticamente; no configures otro comando de arranque.
3. En **Variables**, agregá `LAB_TOKEN` con una cadena aleatoria de al menos 24 caracteres (recomendados 32 o más; no es una contraseña de eBay). Para generar uno localmente: `python -c "import secrets; print(secrets.token_urlsafe(32))"`. No lo subas a GitHub. Por defecto `LAB_AUTORUN=true`, `LAB_NETWORK_DIAGNOSTICS=true`, `LAB_ENABLE_EBAY_LIVE=false`.
4. En **Settings → Networking**, generá un dominio público HTTPS. Configurá el healthcheck `/health` y mantené una sola réplica. El Dockerfile usa el puerto `PORT` inyectado por Railway (8080 si no existe).
5. Opcional, recomendado para conservar historial: adjuntá un volumen a `/data`. Railway advierte que algunos volúmenes montados como root no permiten escribir a imágenes non-root. Si aparece `PermissionError`, configurá `RAILWAY_RUN_UID=0` en el servicio según la documentación oficial, o ajustá permisos del volumen para UID 10001 si tu entorno lo permite. Sin volumen, el historial se conserva mientras dure el contenedor y puede perderse al redeploy.
6. Hacé deploy. En Deploy Logs buscá `service_started`, `run_started`, `test_result` y `run_finished`. La suite comienza automáticamente **en cada arranque**; no hay que invocar un endpoint para la primera ejecución. El servidor responde a `/health` aunque haya pruebas en curso o fallidas.
7. Abrí el dominio en el navegador. Ingresá `LAB_TOKEN` y pulsá **Load latest report**. Podés repetir pruebas, ver el historial, descargar JSON y analizar HTML autorizado sin ejecución de scripts.

No se incluye `railway.toml`: la documentación vigente de Railway indica que Config as Code está deprecado y que los servicios nuevos no pueden activarlo. Dockerfile + ajustes de panel evitan esa dependencia.

## 2. Repetir pruebas con curl

Reemplazá el dominio por el que genere Railway. El endpoint de estado no requiere token; todos los endpoints con resultados y operaciones sí.

### PowerShell (Windows)

```powershell
$base = "https://TU-SERVICIO.up.railway.app"
$token = Read-Host "LAB_TOKEN"
curl.exe -sS "$base/health"
curl.exe -sS -H "Authorization: Bearer $token" "$base/api/runs/latest"
curl.exe -sS -X POST -H "Authorization: Bearer $token" "$base/api/runs"
```

`POST /api/runs` devuelve HTTP 202 y `run_id`. Es asíncrono: el resultado inicial no significa que la suite haya terminado. Consultá el informe (podés repetir el GET hasta que `status` deje de ser `running`):

```powershell
curl.exe -sS -H "Authorization: Bearer $token" "$base/api/runs/latest" -o resultado.json
curl.exe -sS -H "Authorization: Bearer $token" "$base/api/runs"
```

Para consultar una ejecución concreta, reemplazá `RUN_ID`:

```powershell
curl.exe -sS -H "Authorization: Bearer $token" "$base/api/runs/RUN_ID" -o resultado.json
```

Para analizar una página HTML guardada con permiso, sin que Railway navegue ni realice otra consulta:

```powershell
curl.exe -sS -X POST -H "Authorization: Bearer $token" -H "Content-Type: text/html" --data-binary "@pagina.html" "$base/api/inspect" -o inspeccion.json
```

Podés hacer lo mismo con dos documentos (HTML original y DOM guardado) y comparar los JSON resultantes. No uses HTML que contenga cookies, tokens, datos de cuentas o información personal. El inspector no ejecuta JavaScript ni conserva el HTML original.

### Bash (Linux/macOS)

```bash
BASE='https://TU-SERVICIO.up.railway.app'
read -rs -p 'LAB_TOKEN: ' TOKEN; echo
curl -sS "$BASE/health"
curl -sS -X POST -H "Authorization: Bearer $TOKEN" "$BASE/api/runs"
curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/runs/latest" -o resultado.json
```

Si hay una ejecución en curso, otro POST devuelve `409` con su ID: no se crea una segunda suite concurrente. `401` indica token inválido; `503` indica que falta un token válido en Railway. No expongas el token en URLs, capturas, repositorios ni informes.

## 3. Qué prueba el primer arranque

| Prueba | Entorno | Qué mide |
|---|---|---|
| E01 | Local real | Runtime y escritura de informes en SQLite |
| E02 | Simulación HTTP | 200, 302, 403, 404, 429, 503; sin conexión externa |
| E03 (12 casos) | HTML sintético | Active, sold, ended, out of stock, auction, ambiguous, conflicts, challenge, login, stale button, missing price, related products |
| E04 | HTML sintético | Título, precio, moneda, imágenes y campos desconocidos |
| E05 | Simulación | Decisión ante compra confirmada, rechazada o incierta (sin transacción) |
| E06 | Red real | HTTPS contra example.com, host neutro |
| E07 | DNS real | Resolución de www.ebay.com; no se hace una consulta HTTP a eBay |
| E08 | HTTP real condicionado | Hasta tres publicaciones especificadas, exclusivamente con permiso expreso de eBay |
| E09–E13 | Pendiente | Navegador, login, checkout, correo, conexión WordPress/Stripe |

Resultado esperado de un arranque con red disponible y sin autorización de eBay: 18 PASS y 6 SKIPPED. Con la red neutral desactivada: 16 PASS y 8 SKIPPED. Un fallo en DNS/HTTPS no bloquea el despliegue. Los números pueden variar si una prueba falla o se habilita la integración autorizada.

### Sobre la prueba HTTP real de eBay

La política vigente de eBay exige autorización expresa para acceso automatizado, incluso sin autenticación. La cuenta de desarrollador rechazada no concede ese permiso. Por eso el arranque por defecto **no solicita páginas de productos a eBay**. E07 solo verifica DNS; el resultado no demuestra que sea posible consultar publicaciones. E08 aparece como SKIPPED con explicación.

Si se obtiene autorización expresa de eBay para realizar las consultas web descritas, se puede configurar `LAB_ENABLE_EBAY_LIVE=true`, `LAB_EBAY_PERMISSION_REF` (referencia interna no secreta de la autorización real) y `LAB_EBAY_LISTING_IDS` (de uno a tres IDs expresamente cubiertos por ese permiso, separados por comas). La referencia no verifica el permiso por sí sola. No se debe activar mientras no exista. El modo realiza GET de solo lectura sin credenciales, con identidad explícita, sin redirecciones automáticas, sin proxies ni reintentos. Ante bloqueo, login, estado desconocido u otro fallo se detiene la serie. No realiza scraping masivo, evasión de restricciones ni compras. Un HTTP 200 o un resultado AVAILABLE no prueba que el producto pueda adquirirse.

En tanto no exista permiso, usá el inspector offline con documentos cuyo uso esté autorizado. La navegación manual ordinaria del operador puede servir para comparar lo que ve con y sin cuenta; no introduzcas aquí credenciales ni datos de sesión.

## 4. Interpretar los informes

Cada evento de prueba aparece en stdout como JSON de una línea, con hora UTC, `run_id`, nombre, modo, resultado y duración. Los informes completos se conservan en SQLite, con hasta 50 ejecuciones. Los textos e imágenes de terceros no se imprimen en los logs; pueden estar presentes en el informe protegido si se realiza una prueba autorizada.

- `PASS`: una aserción controlada o una comprobación de conectividad se superó.
- `FAIL`: una comprobación falló. Revisar `error_type`, resultado esperado/observado o estado de red.
- `OBSERVED`: resultado de HTTP real, sin comparación con verdad de referencia. No significa éxito comercial. Revisar `state`, `http_status`, `coverage_pct` y los campos recuperados.
- `SKIPPED`: no ejecutada, con motivo explícito. No cuenta como éxito.
- `interrupted`: la ejecución no terminó antes de reiniciarse el proceso.

Estados del catálogo: AVAILABLE (señales concordantes de precio fijo y stock; **no verificación de checkout**), SOLD, ENDED, OUT_OF_STOCK, AUCTION, UNKNOWN, LOGIN_REQUIRED, ACCESS_DENIED, RATE_LIMITED, REDIRECT, NOT_FOUND, NETWORK_ERROR, HTTP_ERROR y otros estados técnicos. Un 404 no demuestra que el producto se vendió. Un conflicto de señales nunca se marca AVAILABLE.

Campos disponibles si están presentes en metadatos: título, descripción (no necesariamente completa), imágenes (URLs; no se descargan), precio, divisa, tipo de compra, cantidad estructurada y características numismáticas. Cada campo incluye procedencia cuando se encuentra. Envío a Nueva York, elegibilidad de compra, descripción completa y cualquier dato desconocido se mantienen en `null`; no se infieren. `coverage_pct` se calcula sobre 11 campos definidos, incluidos datos aún no recuperados. No es precisión.

`/health` solo confirma que el servicio funciona; no certifica el éxito de una prueba ni la integración con eBay. No hay polling programado continuo ni compras reales. El volumen SQLite guarda el histórico; los logs de Railway muestran el diagnóstico del arranque.

## 5. Desarrollo local

Con Python 3.12 (también se verificó el código en el entorno local indicado en `docs/VALIDATION.md`):

```bash
python -m venv .venv
# Activar el entorno según tu sistema operativo.
pip install -r requirements-dev.txt
python -m pytest -q
```

En PowerShell:

```powershell
$env:LAB_TOKEN = "<un token aleatorio de 32 caracteres>"
$env:LAB_NETWORK_DIAGNOSTICS = "false"
$env:LAB_ENABLE_EBAY_LIVE = "false"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1
```

Con Docker (sin una redirección de puerto pública innecesaria):

```bash
docker build -t oldscoins-lab .
docker run --rm -p 127.0.0.1:8080:8080 -e LAB_TOKEN -e LAB_NETWORK_DIAGNOSTICS=false oldscoins-lab
```

El archivo `.env.example` es una guía; la aplicación lee variables del entorno y no carga automáticamente archivos `.env`. CI ejecuta pruebas offline al subir cambios al repositorio.

## 6. Siguiente etapa

No integrar WooCommerce ni Stripe hasta analizar los resultados. Primero revisar `run_finished`, exportar `resultado.json` y examinar qué campos faltan en el inspector. El laboratorio no implementa sesiones eBay, Playwright, rotación de IP, compra, correo o sincronización comercial; esos casos figuran explícitamente como pendientes. El costo adicional de licencias es cero; el alojamiento Railway y su volumen pueden tener costo según el plan y consumo.

## Referencias oficiales

- eBay User Agreement: https://www.ebay.com/help/policies/member-behaviour-policies/user-agreement?id=4259
- Railway Dockerfiles: https://docs.railway.com/builds/dockerfiles
- Railway Healthchecks: https://docs.railway.com/deployments/healthchecks
- Railway Volumes: https://docs.railway.com/volumes
- Railway Logs: https://docs.railway.com/observability/logs
- Railway Config as Code (deprecation): https://docs.railway.com/config-as-code
