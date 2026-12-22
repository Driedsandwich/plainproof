"""Boundary regression tests and correct-use controls without a browser."""
import asyncio
import importlib.util
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import types
import unittest
from base64 import b64decode
from contextlib import closing, nullcontext
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from socketserver import BaseServer
from unittest.mock import AsyncMock, patch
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

from plainproof.agent import Driver, execute_batch, operate
from plainproof.common import CONFIRM, app_server
from plainproof.judge import evaluate
from plainproof.receipt import write
from plainproof.repair import repair
from plainproof.replay import replay
from plainproof.runner import Config, new_receipt
from web.server import make_server

WORKSPACE = Path(__file__).resolve().parents[1]
LOOPBACK = '127.0.0.1'
ENTRY_URL = 'http://127.0.0.1:9/'
NEXT_URL = ENTRY_URL + 'next.html'
MARKER = 'check-boundary-42'
PNG = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNg'
                'YGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC')
TYPE_MARKER = {'type': 'type', 'text': MARKER}
CLICK = {'type': 'click', 'button': 'left', 'x': 3, 'y': 4}
ACTION_LIMIT = 64
TYPING_ERROR = '^Typed text must be the run marker$'
RUN_CSP = ("sandbox; default-src 'none'; img-src data:; "
           "style-src 'unsafe-inline'; frame-ancestors 'none'")


def nonregular_file_info(path):
    info = path.stat()
    fstat = os.fstat

    def check(fd):
        current = fstat(fd)
        if (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino):
            return os.stat_result((stat.S_IFIFO, *current[1:]))
        return current

    return patch('os.fstat', side_effect=check)


class InProcessHTTPServer(BaseServer):
    """Provide the production request handler when socket I/O is blocked."""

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


class LocalHTTPTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORKSPACE)))
        self.in_process_server = None
        try:
            with socket.socket() as probe:
                probe.bind((LOOPBACK, 0))
        except PermissionError:
            self.enterContext(patch('plainproof.common.ThreadingHTTPServer',
                                    new=self.make_in_process_server))
            self.enterContext(patch('web.server.ThreadingHTTPServer',
                                    new=self.make_in_process_server))

    def make_in_process_server(self, address, handler):
        self.in_process_server = InProcessHTTPServer(address, handler)
        return self.in_process_server

    def request(self, port, path, *, method='GET', body=None, headers=None):
        with closing(HTTPConnection(LOOPBACK, port, timeout=5)) as connection:
            if self.in_process_server is not None:
                connection.sock = BufferedHTTPExchange(self.in_process_server)
            connection.request(method, path, body=body, headers=headers or {})
            with connection.getresponse() as response:
                return response.status, response.headers, response.read()


class AppServerTests(LocalHTTPTests):
    def setUp(self):
        super().setUp()
        self.app = self.root / 'app'
        self.app.mkdir()
        (self.app / 'index.html').write_bytes(b'<h1>Boundary check app</h1>')

    def get(self, path):
        with app_server(directory=self.app) as url:
            return self.request(urlsplit(url).port, path)

    def test_unit_app_server_rejects_symlinked_directory(self):
        outside = self.root / 'outside'
        outside.mkdir()
        sentinel = b'boundary-fixture-outside-app'
        (outside / 'fixture.txt').write_bytes(sentinel)
        (self.app / 'linked').symlink_to(outside, target_is_directory=True)

        status, _, body = self.get('/linked/fixture.txt')

        self.assertTrue(status == 404 or sentinel not in body,
                        'The response served the sentinel through a directory symlink')

    def test_unit_app_server_serves_regular_subdirectory_file(self):
        subdirectory = self.app / 'assets'
        subdirectory.mkdir()
        expected = b'\x00\x01Boundary fixture\xff'
        (subdirectory / 'fixture.bin').write_bytes(expected)

        status, _, body = self.get('/assets/fixture.bin')

        self.assertEqual((status, body), (200, expected))

    def test_unit_app_server_serves_root_index(self):
        status, _, body = self.get('/')

        self.assertEqual((status, body), (200, b'<h1>Boundary check app</h1>'))

def end_check(text, kind='text_visible'):
    return {'id': 'check', 'kind': kind, 'text': text, 'when': 'end'}


def end_checkpoint(text):
    return {'id': 'end', 'source': 'end', 'page_text': text, 'screenshot': 'shots/end.png'}


class VerdictTests(unittest.TestCase):
    def test_unit_verdict_requires_executed_actions_even_when_check_passes(self):
        verdict, results, reason = evaluate(
            [end_check('Ready')], [end_checkpoint('Ready')], 'model_finished',
            agent_task='Observe the page.', marker=MARKER,
            steps=[{'actions': [CLICK], 'executed': []}])

        self.assertIs(results[0]['passed'], True)
        self.assertEqual((verdict, reason), ('INCONCLUSIVE', 'no_actions_executed'))

    def test_unit_verdict_passes_when_marker_only_in_check_was_seen(self):
        verdict, _, _ = evaluate(
            [end_check(MARKER, 'text_absent')], [end_checkpoint('Item removed')], 'model_finished',
            agent_task='Remove the test item.', marker=MARKER,
            steps=[{'marker_seen': True, 'executed': [CLICK]}])

        self.assertEqual(verdict, 'PASS')

    def test_unit_verdict_guards_marker_only_in_check_when_unseen(self):
        verdict, results, reason = evaluate(
            [end_check(MARKER, 'text_absent')], [end_checkpoint('No test item')], 'model_finished',
            agent_task='Remove the test item.', marker=MARKER,
            steps=[{'marker_seen': False, 'executed': [CLICK]}])

        self.assertIs(results[0]['passed'], True)
        self.assertEqual((verdict, reason), ('INCONCLUSIVE', 'marker_never_seen'))

    def test_unit_verdict_checks_unseen_marker_before_no_actions(self):
        verdict, _, reason = evaluate(
            [end_check('Ready')], [end_checkpoint('Ready')], 'model_finished',
            agent_task=f'Type {MARKER}.', marker=MARKER, steps=[])

        self.assertEqual((verdict, reason), ('INCONCLUSIVE', 'marker_never_seen'))

    def test_unit_verdict_passes_normal_marker_plan(self):
        verdict, _, _ = evaluate(
            [end_check(MARKER)], [end_checkpoint(f'New item: {MARKER}')], 'model_finished',
            agent_task=f'Type {MARKER}.', marker=MARKER,
            steps=[{'marker_seen': True, 'executed': [TYPE_MARKER]}])

        self.assertEqual(verdict, 'PASS')


class ReceiptTests(unittest.TestCase):
    def test_unit_receipt_explains_no_actions_executed(self):
        receipt = {
            'requirement': 'Show Ready',
            'steps': [],
            'checkpoints': [],
            'check_results': [],
            'stop_reason': 'model_finished',
            'verdict': 'INCONCLUSIVE',
            'verdict_reason': 'no_actions_executed',
        }
        with tempfile.TemporaryDirectory(dir=WORKSPACE) as tmp:
            out = Path(tmp)
            write(out, receipt)
            page = (out / 'receipt.html').read_text(encoding='utf-8')

        self.assertIn(
            'The operator executed no actions, so the checks were not exercised.',
            page,
        )


class Mouse:
    def __init__(self, page, next_url):
        self.page = page
        self.next_url = next_url

    async def move(self, x, y):
        pass

    async def click(self, x, y, *, button):
        self.page.url = self.next_url


class Keyboard:
    def __init__(self):
        self.typed = []
        self.pressed = []

    async def insert_text(self, text):
        self.typed.append(text)

    async def press(self, keys):
        self.pressed.append(keys)


class Page:
    def __init__(self, next_url):
        self.url = ENTRY_URL
        self.mouse = Mouse(self, next_url)
        self.keyboard = Keyboard()
        self.main_frame = self
        self.listeners = {}

    def on(self, name, handler):
        self.listeners.setdefault(name, []).append(handler)

    def remove_listener(self, name, handler):
        self.listeners[name].remove(handler)

    async def reload(self, **kwargs):
        pass

    async def evaluate(self, script, arg=None):
        return arg in self.keyboard.typed

    async def screenshot(self, path=None, full_page=False):
        if path is not None:
            file = Path(path)
            if file.parent.is_dir():
                file.write_bytes(PNG)
        return PNG

    def is_closed(self):
        return False


class DriverTests(unittest.IsolatedAsyncioTestCase):
    def make_driver(self, next_url=ENTRY_URL):
        out = self.enterContext(tempfile.TemporaryDirectory(dir=WORKSPACE))
        config = Config(out=out, mock=True, approve_confirmations=True)
        receipt = new_receipt(config)
        receipt['marker'] = MARKER
        page = Page(next_url)
        return Driver(page, ENTRY_URL, Path(out), receipt, lambda event: None), config

    async def run_operator_batch(self, *, confirmed, next_url):
        driver, config = self.make_driver(next_url)
        checks = [{'code': CONFIRM}] if confirmed else []
        create = AsyncMock(side_effect=[
            {'id': 'r1', 'output': [{
                'type': 'computer_call',
                'call_id': 'c1',
                'actions': [CLICK, TYPE_MARKER],
                'pending_safety_checks': checks,
            }]},
            {'id': 'r2', 'output': [{
                'type': 'message', 'content': [{'type': 'output_text', 'text': 'Done'}],
            }]},
        ])
        await operate(create, driver, 'Use the app.', PNG, driver.receipt, config)
        return driver.page, driver.receipt['steps'][0]

    async def test_unit_typing_accepts_exact_marker(self):
        driver, _ = self.make_driver()

        await driver.execute(TYPE_MARKER)

        self.assertEqual(driver.page.keyboard.typed, [MARKER])

    async def test_unit_keypress_rejects_printable_character(self):
        driver, _ = self.make_driver()

        with self.assertRaisesRegex(ValueError, TYPING_ERROR):
            await driver.execute({'type': 'keypress', 'keys': ['a']})

        self.assertEqual(driver.page.keyboard.pressed, [])

    async def test_unit_keypress_rejects_shift_with_printable_character(self):
        driver, _ = self.make_driver()

        with self.assertRaisesRegex(ValueError, TYPING_ERROR):
            await driver.execute({'type': 'keypress', 'keys': ['SHIFT', 'a']})

        self.assertEqual(driver.page.keyboard.pressed, [])

    async def test_unit_keypress_allows_enter(self):
        driver, _ = self.make_driver()

        await driver.execute({'type': 'keypress', 'keys': ['ENTER']})

        self.assertEqual(driver.page.keyboard.pressed, ['Enter'])

    async def test_unit_keypress_allows_control_shortcut(self):
        driver, _ = self.make_driver()

        await driver.execute({'type': 'keypress', 'keys': ['CTRL', 'a']})

        self.assertEqual(driver.page.keyboard.pressed, ['Control+a'])

    async def test_unit_replay_batch_rejects_nonmarker_text(self):
        driver, _ = self.make_driver()
        record = {'executed': []}

        with self.assertRaisesRegex(ValueError, TYPING_ERROR):
            await execute_batch(driver, [{'type': 'type', 'text': MARKER + ' extra'}], record)

        self.assertEqual(driver.page.keyboard.typed, [])

    async def test_unit_approval_executes_all_actions_on_entry_page(self):
        page, record = await self.run_operator_batch(confirmed=True, next_url=ENTRY_URL)

        self.assertEqual(record['executed'], [CLICK, TYPE_MARKER])
        self.assertEqual(page.keyboard.typed, [MARKER])

    async def test_unit_approval_skips_remaining_actions_after_navigation(self):
        page, record = await self.run_operator_batch(confirmed=True, next_url=NEXT_URL)

        self.assertEqual(record['executed'], [CLICK])
        self.assertEqual(page.keyboard.typed, [])
        self.assertEqual(record.get('interrupted'), 'left the approved page; remaining actions skipped')

    async def test_unit_approval_unconfirmed_batch_continues_after_navigation(self):
        page, record = await self.run_operator_batch(confirmed=False, next_url=NEXT_URL)

        self.assertEqual(page.url, NEXT_URL)
        self.assertEqual(record['executed'], [CLICK, TYPE_MARKER])
        self.assertEqual(page.keyboard.typed, [MARKER])

    async def test_approval_remembers_main_frame_navigation(self):
        driver, _ = self.make_driver()
        page = driver.page

        async def click(*args, **kwargs):
            # The event reports navigation independently of the current page URL.
            with patch.object(page, 'main_frame', types.SimpleNamespace(url=NEXT_URL)):
                for notify in page.listeners.get('framenavigated', []):
                    notify(page.main_frame)

        record = {'executed': []}
        with patch.object(page.mouse, 'click', click):
            await execute_batch(driver, [CLICK, TYPE_MARKER], record, confirmed=True)

        self.assertEqual(record['executed'], [CLICK])
        self.assertIn('left the approved page', record['interrupted'])
        self.assertEqual(page.listeners['framenavigated'], [])

    async def test_approval_ends_for_the_rest_of_a_response(self):
        for first_checks in ([{'code': CONFIRM}], []):
            with self.subTest(first_call_confirmed=bool(first_checks)):
                driver, config = self.make_driver()
                page = driver.page

                async def click(*args, **kwargs):
                    # Leave the entry page and return before the action ends.
                    with patch.object(page, 'main_frame', types.SimpleNamespace(url=NEXT_URL)):
                        for notify in list(page.listeners.get('framenavigated', [])):
                            notify(page.main_frame)

                create = AsyncMock(return_value={'id': 'r1', 'output': [
                    {'type': 'computer_call', 'call_id': 'c1', 'actions': [CLICK],
                     'pending_safety_checks': first_checks},
                    {'type': 'computer_call', 'call_id': 'c2', 'actions': [TYPE_MARKER],
                     'pending_safety_checks': [{'code': CONFIRM}]},
                ]})
                with patch.object(page.mouse, 'click', click):
                    reason = await operate(create, driver, 'Use the app.', PNG, driver.receipt, config)

                self.assertEqual(reason, 'safety_check')
                self.assertEqual(driver.receipt['steps'][0]['executed'], [CLICK])
                self.assertEqual(page.listeners['framenavigated'], [])

    async def test_approval_covers_every_call_of_a_response_on_the_entry_page(self):
        driver, config = self.make_driver()
        call = {'type': 'computer_call', 'pending_safety_checks': [{'code': CONFIRM}]}
        create = AsyncMock(side_effect=[
            {'id': 'r1', 'output': [{**call, 'call_id': 'c1', 'actions': [CLICK]},
                                    {**call, 'call_id': 'c2', 'actions': [TYPE_MARKER]}]},
            {'id': 'r2', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'Done'}]}]},
        ])

        self.assertEqual(await operate(create, driver, 'Use the app.', PNG, driver.receipt, config), 'model_finished')
        self.assertEqual(driver.receipt['steps'][0]['executed'], [CLICK, TYPE_MARKER])

    async def test_approval_keeps_fragment_navigation_and_subframes_in_scope(self):
        driver, _ = self.make_driver()
        page = driver.page

        async def click(*args, **kwargs):
            page.url = ENTRY_URL + '#details'
            for notify in page.listeners.get('framenavigated', []):
                notify(page.main_frame)
                notify(types.SimpleNamespace(url=NEXT_URL))

        record = {'executed': []}
        with patch.object(page.mouse, 'click', click):
            await execute_batch(driver, [CLICK, TYPE_MARKER], record, confirmed=True)

        self.assertEqual(record['executed'], [CLICK, TYPE_MARKER])
        self.assertNotIn('interrupted', record)

    async def operator_actions(self, counts):
        driver, config = self.make_driver()
        create = AsyncMock(side_effect=[
            {'id': 'r1', 'output': [
                {'type': 'computer_call', 'call_id': f'c{i}', 'actions': [CLICK] * count}
                for i, count in enumerate(counts)]},
            {'id': 'r2', 'output': [{
                'type': 'message', 'content': [{'type': 'output_text', 'text': 'Done'}],
            }]},
        ])
        stop = await operate(create, driver, 'Use the app.', PNG, driver.receipt, config)
        return stop, driver.receipt['steps'][0]['executed']

    async def test_operator_caps_total_actions_per_response(self):
        self.assertEqual(await self.operator_actions([ACTION_LIMIT, 1]), ('max_actions', []))

    async def test_operator_accepts_actions_at_response_limit(self):
        self.assertEqual(await self.operator_actions([ACTION_LIMIT - 1, 1]),
                         ('model_finished', [CLICK] * ACTION_LIMIT))

    async def replay_actions(self, counts):
        driver, config = self.make_driver()
        source = Path(config.out) / 'source'
        source.mkdir()
        config.out = str(Path(config.out) / 'replay')
        original = new_receipt(config)
        original.update(verdict='PASS', stop_reason='model_finished',
                        resolved_plan={'agent_task': 'Read the heading.', 'checks': [end_check('Ready')]},
                        steps=[{'executed': [CLICK] * count} for count in counts])
        (source / 'receipt.json').write_text(json.dumps(original), encoding='utf-8')
        browser = types.SimpleNamespace(close=AsyncMock())
        with (patch('plainproof.replay.app_server', return_value=nullcontext(ENTRY_URL)),
              patch('plainproof.replay.async_playwright', return_value=nullcontext()),
              patch('plainproof.replay.sandbox', return_value=(browser, driver.page)),
              patch.object(driver.page, 'evaluate', return_value='Ready')):
            return await replay(source, config)

    async def test_replay_caps_actions_per_receipt_step(self):
        result = await self.replay_actions([1, ACTION_LIMIT + 1, 1])
        self.assertEqual((result['stop_reason'], result['verdict']), ('max_actions', 'INCONCLUSIVE'))
        self.assertEqual([s['executed'] for s in result['steps']], [[CLICK], []])

    async def test_replay_accepts_actions_at_step_limit(self):
        result = await self.replay_actions([ACTION_LIMIT, 1])
        self.assertEqual((result['stop_reason'], result['verdict']), ('model_finished', 'PASS'))
        self.assertEqual([len(s['executed']) for s in result['steps']], [ACTION_LIMIT, 1])


class Fixer:
    async def propose(self, context, png, app_dir, out, record):
        return {
            'diagnosis': 'Expected heading is missing',
            'risk': 'Heading text only',
            'edits': [{'path': 'index.html', 'find': 'Old heading', 'replace': 'New heading'}],
        }


class RepairTests(unittest.IsolatedAsyncioTestCase):
    BUDGET = 5

    def make_source(self, step_count):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORKSPACE)))
        app = root / 'app'
        app.mkdir()
        (app / 'index.html').write_text('<h1>Old heading</h1>', encoding='utf-8')
        source = root / 'source'
        (source / 'shots').mkdir(parents=True)
        (source / 'shots/end.png').write_bytes(PNG)
        check = end_check('New heading')
        receipt = {
            'format_version': 1,
            'verdict': 'FAIL',
            'requirement': 'Show New heading',
            'resolved_plan': {'agent_task': 'Inspect the heading.', 'checks': [check]},
            'steps': [{'executed': [CLICK]} for _ in range(step_count)],
            'check_results': [{'check': check, 'passed': False, 'screenshot': 'shots/end.png'}],
            'checkpoints': [end_checkpoint('Old heading')],
        }
        (source / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
        config = Config(out=str(root / 'out'), app_dir=str(app), mock=True,
                        max_steps=self.BUDGET, timeout_s=60)
        return source, config

    async def test_unit_repair_replays_with_configured_budget(self):
        source, config = self.make_source(self.BUDGET - 1)
        with patch('plainproof.repair.replay', return_value={'verdict': 'PASS', 'checkpoints': []}) as replay:
            result = await repair(source, config, fixer_impl=Fixer())

        replay.assert_awaited_once()
        _, replay_config = replay.await_args.args
        self.assertEqual(replay_config.max_steps, self.BUDGET)
        self.assertEqual(result['verdict'], 'FIXED')

    async def test_unit_repair_rejects_source_over_budget(self):
        source, config = self.make_source(self.BUDGET + 1)
        with patch('plainproof.repair.replay', return_value={'verdict': 'PASS', 'checkpoints': []}) as replay:
            result = await repair(source, config, fixer_impl=Fixer())

        self.assertEqual(result['verdict'], 'REPAIR_REJECTED')
        self.assertIn('--max-steps', result['reason'])
        replay.assert_not_awaited()

    async def test_repair_checks_the_action_limit_before_proposing(self):
        source, config = self.make_source(1)
        path = source / 'receipt.json'
        original = json.loads(path.read_text(encoding='utf-8'))
        original['steps'][0]['executed'] = [CLICK] * (ACTION_LIMIT + 1)
        path.write_text(json.dumps(original), encoding='utf-8')
        fixer = Fixer()
        with (patch.object(fixer, 'propose', wraps=fixer.propose) as propose,
              patch('plainproof.repair.replay', return_value={'verdict': 'PASS', 'checkpoints': []})):
            result = await repair(source, config, fixer_impl=fixer)

        self.assertEqual(result['verdict'], 'REPAIR_REJECTED')
        self.assertIn('action limit', result['reason'])
        propose.assert_not_awaited()

    async def test_repair_passes_the_remaining_time_to_each_stage(self):
        source, config = self.make_source(1)
        async def replay_with_work(receipt_dir, replay_config):
            await asyncio.sleep(.01)
            return {'verdict': 'PASS', 'checkpoints': []}

        with (patch('plainproof.repair.asyncio.timeout', wraps=asyncio.timeout) as propose_budget,
              patch('plainproof.repair.replay', side_effect=replay_with_work) as replay,
              patch('plainproof.repair.run', return_value={'verdict': 'PASS'}) as run):
            result = await repair(source, config, fixer_impl=Fixer(), fresh_check=True)

        propose_time = propose_budget.call_args.args[0]
        replay_time = replay.await_args.args[1].timeout_s
        fresh_time = run.await_args.args[0].timeout_s
        self.assertTrue(0 < fresh_time < replay_time < propose_time < config.timeout_s,
                        (fresh_time, replay_time, propose_time, config.timeout_s))
        self.assertEqual((result['verdict'], result['fresh_check_verdict']), ('FIXED', 'PASS'))

    async def test_repair_deadline_bounds_replay(self):
        source, config = self.make_source(1)
        config.timeout_s = .15

        async def replay_with_work(receipt_dir, replay_config):
            await asyncio.sleep(.25)
            return {'verdict': 'PASS', 'checkpoints': []}

        with (patch('plainproof.repair.replay', side_effect=replay_with_work) as replay,
              patch('plainproof.repair.run', return_value={'verdict': 'PASS'}) as run):
            result = await repair(source, config, fixer_impl=Fixer(), fresh_check=True)

        replay.assert_awaited_once()
        self.assertEqual((result['verdict'], result['reason']), ('ERROR', 'Repair time budget exhausted'))
        run.assert_not_awaited()

    async def test_repair_deadline_bounds_optional_fresh_check(self):
        source, config = self.make_source(1)
        config.timeout_s = .15

        async def check_with_work(fresh_config):
            await asyncio.sleep(.25)
            return {'verdict': 'PASS'}

        with (patch('plainproof.repair.replay', return_value={'verdict': 'PASS', 'checkpoints': []}),
              patch('plainproof.repair.run', side_effect=check_with_work) as fresh):
            result = await repair(source, config, fixer_impl=Fixer(), fresh_check=True)

        fresh.assert_awaited_once()
        self.assertEqual((result['verdict'], result['fresh_check_verdict']), ('FIXED', 'ERROR'))
        self.assertEqual(result['fresh_check_result']['error'], 'TimeoutError')


class WebServerTests(LocalHTTPTests):
    RECEIPT_PATH = '/runs/run1/receipt.html'
    PNG_PATH = '/runs/run1/shots/end.png'

    def setUp(self):
        super().setUp()
        run = self.root / 'run1'
        (run / 'shots').mkdir(parents=True)
        (run / 'receipt.json').write_text('{}', encoding='utf-8')
        (run / 'receipt.html').write_text('<p>Boundary receipt fixture</p>', encoding='utf-8')
        (run / 'shots/end.png').write_bytes(PNG)
        server = make_server(0, self.root)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server, server, thread)
        self.port = server.server_port

    @staticmethod
    def stop_server(server, thread):
        server.shutdown()
        thread.join()

    def assert_frame_denied(self, path, expected_status, **request):
        status, headers, _ = self.request(self.port, path, **request)
        self.assertEqual(status, expected_status)
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')

    def test_unit_web_receipt_html_has_sandbox_policy(self):
        status, headers, _ = self.request(self.port, self.RECEIPT_PATH)

        self.assertEqual((status, headers.get_content_type()), (200, 'text/html'))
        self.assertEqual(headers.get('Content-Security-Policy'), RUN_CSP)

    def test_unit_web_serves_run_png(self):
        status, headers, body = self.request(self.port, self.PNG_PATH)

        self.assertEqual((status, headers.get_content_type(), body), (200, 'image/png', PNG))

    def test_unit_web_run_png_has_sandbox_policy(self):
        _, headers, _ = self.request(self.port, self.PNG_PATH)

        self.assertEqual(headers.get('Content-Security-Policy'), RUN_CSP)

    def test_unit_web_root_denies_framing(self):
        self.assert_frame_denied('/', 200)

    def test_unit_web_run_file_denies_framing(self):
        self.assert_frame_denied(self.RECEIPT_PATH, 200)

    def test_unit_web_missing_path_denies_framing(self):
        self.assert_frame_denied('/missing', 404)

    def test_unit_web_foreign_origin_rejection_denies_framing(self):
        self.assert_frame_denied(
            '/api/run', 403, method='POST', body=b'{}',
            headers={'Origin': 'https://foreign.invalid', 'Content-Type': 'application/json'},
        )

    def test_unit_web_unknown_event_job_denies_framing(self):
        self.assert_frame_denied('/events/unknown', 404)

    def test_unit_web_root_csp_blocks_framing_and_keeps_inline_scripts(self):
        status, headers, _ = self.request(self.port, '/')

        self.assertEqual(status, 200)
        self.assertEqual(headers.get('Content-Security-Policy'), "frame-ancestors 'none'")
