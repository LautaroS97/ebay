from contextlib import asynccontextmanager
from pathlib import Path
import secrets
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool
from . import __version__
from .config import Settings
from .parser import inspect_html
from .probes import MAX_HTML
from .store import Store
from .suite import Runner, log


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = Settings.from_env()
    store = Store(cfg.data_dir)
    runner = Runner(cfg, store)
    app.state.cfg, app.state.store, app.state.runner = cfg, store, runner
    log('service_started', version=__version__, autorun=cfg.autorun, api_locked=len(cfg.token)<24,
        deployment=cfg.deployment, ebay_http_enabled=cfg.live_allowed)
    if cfg.autorun:
        runner.start('startup')
    yield


app = FastAPI(title='Oldscoins Bridge Lab', version=__version__, lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
bearer = HTTPBearer(auto_error=False)


def auth(request: Request, credential: HTTPAuthorizationCredentials | None = Depends(bearer)):
    token = request.app.state.cfg.token
    if len(token) < 24:
        raise HTTPException(503, 'Set LAB_TOKEN to a strong secret (at least 24 characters).')
    if not credential or not secrets.compare_digest(credential.credentials.encode(), token.encode()):
        raise HTTPException(401, 'Unauthorized', headers={'WWW-Authenticate':'Bearer'})


def reply(data, status=200):
    return JSONResponse(data, status_code=status, headers={'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff'})


@app.get('/health')
def health(request: Request):
    # Service readiness is independent of supplier or test failures.
    return reply({'status':'ok','version':__version__,'suite_running':bool(request.app.state.runner.current)})


@app.get('/')
def dashboard():
    return FileResponse(Path(__file__).parent/'static'/'index.html', headers={
        'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff', 'Referrer-Policy':'no-referrer',
        'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"})


@app.get('/dashboard.js')
def dashboard_js():
    return FileResponse(Path(__file__).parent/'static'/'dashboard.js', media_type='text/javascript', headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


@app.post('/api/runs', dependencies=[Depends(auth)], status_code=202)
def run_suite(request: Request):
    run_id, busy = request.app.state.runner.start('manual')
    if busy:
        return reply({'status':'busy','run_id':busy,'report_url':f'/api/runs/{busy}'},409)
    return reply({'status':'accepted','run_id':run_id,'report_url':f'/api/runs/{run_id}'},202)


@app.get('/api/runs', dependencies=[Depends(auth)])
def run_history(request: Request):
    return reply({'runs':request.app.state.store.list()})


@app.get('/api/runs/latest', dependencies=[Depends(auth)])
def latest(request: Request):
    result = request.app.state.store.get()
    if not result:
        raise HTTPException(404,'No runs yet.')
    return reply(result)


@app.get('/api/runs/{run_id}', dependencies=[Depends(auth)])
def get_run(request: Request, run_id: str):
    result = request.app.state.store.get(run_id)
    if not result:
        raise HTTPException(404,'Run not found.')
    return reply(result)


@app.post('/api/inspect', dependencies=[Depends(auth)])
async def inspect_document(request: Request):
    # Only offline bytes, no navigation or arbitrary URL fetch. Do not store source HTML.
    size = request.headers.get('content-length')
    if size and (not size.isdecimal() or int(size)>MAX_HTML):
        raise HTTPException(413,'Document too large (max 2 MB).')
    if request.headers.get('content-type','').split(';')[0].strip().lower() not in {'text/html','text/plain','application/octet-stream'}:
        raise HTTPException(415,'Send HTML bytes using Content-Type: text/html.')
    body = bytearray()
    async for chunk in request.stream():
        if len(body)+len(chunk)>MAX_HTML:
            raise HTTPException(413,'Document too large (max 2 MB).')
        body.extend(chunk)
    if not body.strip():
        raise HTTPException(422,'Empty document.')
    result = await run_in_threadpool(inspect_html, body.decode('utf-8', errors='replace'))
    result['diagnostics']['mode'] = 'operator_supplied_html'
    result['diagnostics']['verified_live'] = False
    log('offline_inspection', bytes=len(body), status=result['availability']['status'], coverage_pct=result['diagnostics']['coverage_pct'], missing_fields=result['diagnostics']['missing_fields'])
    return reply(result)
