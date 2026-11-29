"""Files under the run directory must not become active control-origin HTML."""
import importlib.util
import sys
import tempfile
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

try:
    _has_playwright = importlib.util.find_spec('playwright') is not None
except (ImportError, ValueError):
    _has_playwright = 'playwright' in sys.modules
if not _has_playwright:
    _pw = types.ModuleType('playwright')
    _api = types.ModuleType('playwright.async_api')
    _api.async_playwright = lambda: None
    _pw.async_api = _api
    sys.modules['playwright'] = _pw
    sys.modules['playwright.async_api'] = _api

from web.server import make_server

SENTINEL = 'app-copy-sentinel-91cd'
PATH = '/runs/run1/patched_app/index.html'


def test_app_copy_is_not_active_html():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        (out / 'run1' / 'patched_app').mkdir(parents=True)
        (out / 'run1' / 'repair.json').write_text('{}', encoding='utf-8')
        (out / 'run1' / 'patched_app' / 'index.html').write_text(
            '<html><body><script>' + SENTINEL + '</script></body></html>', encoding='utf-8')
        server = make_server(0, out)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            try:
                response = urllib.request.urlopen(base + PATH, timeout=5)
                status, headers, body = response.status, response.headers, response.read()
            except urllib.error.HTTPError as error:
                status, headers, body = error.code, error.headers, error.read()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    ctype = headers.get('Content-Type', '') or ''
    csp = (headers.get('Content-Security-Policy', '') or '').lower()
    disposition = (headers.get('Content-Disposition', '') or '').lower()
    active = status == 200 and 'text/html' in ctype and SENTINEL in body.decode('utf-8', 'replace')
    blocked_by_csp = (('sandbox' in csp and 'allow-scripts' not in csp) or
                      "script-src 'none'" in csp or "default-src 'none'" in csp)
    assert not active or blocked_by_csp or 'attachment' in disposition, (status, ctype, csp, disposition)


if __name__ == '__main__':
    test_app_copy_is_not_active_html()
    print('PASS app copy is not active control-origin HTML')
