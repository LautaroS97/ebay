import socket
import time
from urllib.parse import urlsplit
import httpx
from .parser import inspect_html

MAX_HTML = 2_000_000
UA = 'OldscoinsBridgeLab/0.1 (read-only diagnostics; no authentication)'


def elapsed(start):
    return round((time.monotonic() - start)*1000, 1)


def dns_ebay():
    start = time.monotonic()
    try:
        addresses = socket.getaddrinfo('www.ebay.com', 443, type=socket.SOCK_STREAM)
        families = sorted({socket.AddressFamily(a[0]).name for a in addresses})
        return {'outcome': 'PASS', 'host': 'www.ebay.com', 'families': families, 'duration_ms': elapsed(start),
                'note': 'DNS only; no HTTP request and no proof of listing access.'}
    except OSError as exc:
        return {'outcome': 'FAIL', 'host': 'www.ebay.com', 'error_type': type(exc).__name__, 'duration_ms': elapsed(start)}


def response_state(status):
    if status in (401, 403): return 'ACCESS_DENIED'
    if status == 429: return 'RATE_LIMITED'
    if 300 <= status < 400: return 'REDIRECT'
    if status in (404, 410): return 'NOT_FOUND'  # not proof of a sold listing
    if status != 200: return 'HTTP_ERROR'
    return 'HTTP_OK'


def fetch_fixed(url, *, listing_id=None, transport=None):
    """One read-only GET, fixed destinations only, no redirect, proxy, credentials or retry."""
    if url != 'https://example.com/' and (not listing_id or not listing_id.isascii() or not listing_id.isdigit() or not 9 <= len(listing_id) <= 15 or url != f'https://www.ebay.com/itm/{listing_id}'):
        raise ValueError('Destination not allowed')
    start = time.monotonic()
    data = {'host': urlsplit(url).hostname, 'listing_id': listing_id, 'method': 'GET'}
    try:
        with httpx.Client(timeout=httpx.Timeout(10, connect=5), follow_redirects=False,
                          trust_env=False, transport=transport,
                          headers={'User-Agent': UA, 'Accept': 'text/html,application/xhtml+xml'}) as client:
            with client.stream('GET', url) as r:
                state = response_state(r.status_code)
                data.update(http_status=r.status_code, state=state, content_type=r.headers.get('content-type','')[:160],
                            retry_after_present='retry-after' in r.headers)
                if state != 'HTTP_OK':
                    # Never follow redirects or retry a blocked request.
                    data['redirect_present'] = 'location' in r.headers
                    return {**data, 'duration_ms': elapsed(start)}
                if 'html' not in data['content_type'].casefold():
                    return {**data, 'state': 'UNEXPECTED_CONTENT', 'duration_ms': elapsed(start)}
                body = bytearray()
                for chunk in r.iter_bytes(chunk_size=16384):
                    if len(body) + len(chunk) > MAX_HTML or time.monotonic() - start > 20:
                        return {**data, 'state': 'BODY_LIMIT', 'duration_ms': elapsed(start)}
                    body.extend(chunk)
                data.update(bytes=len(body), duration_ms=elapsed(start))
                if listing_id:
                    result = inspect_html(body.decode('utf-8', errors='replace'), listing_id)
                    data.update(state=result['availability']['status'], listing=result)
                return data
    except (httpx.HTTPError, OSError) as exc:
        return {**data, 'state': 'NETWORK_ERROR', 'error_type': type(exc).__name__, 'duration_ms': elapsed(start)}
