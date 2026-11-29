"""The loopback control UI must not be frameable by a remote page."""
import importlib.util
import sys
import tempfile
import threading
import types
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


def test_control_ui_rejects_remote_framing():
    with tempfile.TemporaryDirectory() as tmp:
        server = make_server(0, Path(tmp))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            response = urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/', timeout=5)
            xfo = (response.headers.get('X-Frame-Options', '') or '').upper()
            csp = (response.headers.get('Content-Security-Policy', '') or '').lower()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    csp_blocks_frames = 'frame-ancestors' in csp and 'frame-ancestors *' not in csp
    assert xfo in {'DENY', 'SAMEORIGIN'} or csp_blocks_frames, (xfo, csp)


if __name__ == '__main__':
    test_control_ui_rejects_remote_framing()
    print('PASS control UI rejects remote framing')
