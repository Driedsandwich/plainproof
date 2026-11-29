"""App root and verdict boundary tests without a browser or sockets."""
import importlib.util
import sys
import tempfile
import threading
import types
import unittest
from contextlib import closing
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from socketserver import BaseServer
from unittest.mock import patch
from urllib.parse import urlsplit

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

from plainproof.common import app_server
from plainproof.judge import evaluate

WORKSPACE = Path(__file__).resolve().parents[1]
LOOPBACK = '127.0.0.1'
MARKER = 'check-boundary-42'
WAIT = {'type': 'wait'}
CLICK = {'type': 'click', 'button': 'left', 'x': 3, 'y': 4}


class InProcessHTTPServer(BaseServer):
    """Provide the production request handler without socket I/O."""

    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.server_name, self.server_port = address
        self.stopped = threading.Event()

    def serve_forever(self):
        self.stopped.wait()

    def shutdown(self):
        self.stopped.set()


class BufferedHTTPExchange:
    """Pass HTTP wire bytes between HTTPConnection and BaseHTTPRequestHandler."""

    def __init__(self, server):
        self.server = server
        self.request = BytesIO()

    def sendall(self, data):
        self.request.write(data)

    def makefile(self, mode):
        self.request.seek(0)
        response = BytesIO()
        handler_connection = types.SimpleNamespace(
            makefile=lambda mode, buffering: self.request,
            sendall=response.write,
        )
        self.server.finish_request(handler_connection, (LOOPBACK, 0))
        response.seek(0)
        return response

    def close(self):
        self.request.close()


class AppServerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORKSPACE)))

    def make_in_process_server(self, address, handler):
        self.in_process_server = InProcessHTTPServer(address, handler)
        return self.in_process_server

    def get(self, port, path):
        with closing(HTTPConnection(LOOPBACK, port, timeout=5)) as connection:
            connection.sock = BufferedHTTPExchange(self.in_process_server)
            connection.request('GET', path)
            with connection.getresponse() as response:
                return response.status, response.read()

    def test_unit_app_server_rejects_symlinked_root_before_starting(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'index.html').write_bytes(b'<h1>Outside app</h1>')
        linked_app = self.root / 'linked-app'
        linked_app.symlink_to(outside, target_is_directory=True)

        with patch('plainproof.common.ThreadingHTTPServer') as server:
            with self.assertRaisesRegex(ValueError, '^App directory must not be a symlink$'):
                with app_server(directory=linked_app):
                    self.fail('app_server yielded a URL for a symlinked app directory')
            server.assert_not_called()

    def test_unit_app_server_serves_regular_root_under_symlinked_parent(self):
        parent = self.root / 'real-parent'
        app = parent / 'app'
        app.mkdir(parents=True)
        expected = b'<h1>Boundary check app</h1>'
        (app / 'index.html').write_bytes(expected)
        linked_parent = self.root / 'linked-parent'
        linked_parent.symlink_to(parent, target_is_directory=True)

        with patch('plainproof.common.ThreadingHTTPServer', new=self.make_in_process_server):
            with app_server(directory=linked_parent / 'app') as url:
                status, body = self.get(urlsplit(url).port, '/')

        self.assertEqual((status, body), (200, expected))


class VerdictTests(unittest.TestCase):
    def evaluate_actions(self, actions, page_text='Ready'):
        check = {'id': 'check', 'kind': 'text_visible', 'text': 'Ready', 'when': 'end'}
        checkpoint = {'id': 'end', 'source': 'end', 'page_text': page_text, 'screenshot': 'shots/end.png'}
        return evaluate(
            [check], [checkpoint], 'model_finished',
            agent_task='Check whether the page is ready.', marker=MARKER,
            steps=[{'executed': actions}],
        )

    def test_unit_verdict_rejects_wait_only(self):
        verdict, results, reason = self.evaluate_actions([WAIT])

        self.assertIs(results[0]['passed'], True)
        self.assertEqual((verdict, reason), ('INCONCLUSIVE', 'no_actions_executed'))

    def test_unit_verdict_rejects_screenshot_and_move_only(self):
        verdict, results, reason = self.evaluate_actions([
            {'type': 'screenshot'}, {'type': 'move', 'x': 3, 'y': 4},
        ])

        self.assertIs(results[0]['passed'], True)
        self.assertEqual((verdict, reason), ('INCONCLUSIVE', 'no_actions_executed'))

    def test_unit_verdict_passes_with_click_among_waits(self):
        verdict, results, reason = self.evaluate_actions([WAIT, CLICK, WAIT])

        self.assertIs(results[0]['passed'], True)
        self.assertEqual((verdict, reason), ('PASS', None))

    def test_unit_verdict_fails_check_with_click_executed(self):
        verdict, results, reason = self.evaluate_actions([CLICK], page_text='Loading')

        self.assertIs(results[0]['passed'], False)
        self.assertEqual((verdict, reason), ('FAIL', None))
