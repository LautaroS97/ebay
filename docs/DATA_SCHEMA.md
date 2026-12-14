# Data contract

`GET /health`: version, status, suite_running (public, minimal).

`POST /api/runs`: HTTP 202, status, run_id and report_url; HTTP 409 if busy. All `/api/*` endpoints use Bearer authentication.

`GET /api/runs/latest` and `GET /api/runs/{run_id}`: `run_id`, `version`, `trigger`, `started_at`, `ended_at`, `status`, `deployment`, `environment`, `summary`, `tests`, `duration_ms`, `peak_process_rss_mb`. A running report is updated after each completed test. `peak_process_rss_mb` is process high-water RSS (Linux/macOS), not an isolated memory measurement.

Each test: `test`, `mode`, `outcome`, `duration_ms`, plus case-dependent diagnostic fields. `record` is a synthetic parsed product; `listing` is an observation from the optional authorized read-only request. Unknown data is null. Logs intentionally omit both raw product records and full HTML.

`POST /api/inspect`: raw UTF-8 HTML body, max 2 MB, content type `text/html`. No URL input or remote fetch, no script execution. Does not write HTML or its result to SQLite; caller can save JSON. The response includes `diagnostics.verified_live=false`.

Example parser result: see `docs/sample-startup-report.json` (controlled local test, not a Railway or eBay response).
