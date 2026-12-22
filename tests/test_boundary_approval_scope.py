"""Approved actions must stop once the exact entry page is left."""
import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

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

from plainproof.agent import Driver, operate
from plainproof.common import CONFIRM, empty_usage

URL = 'http://127.0.0.1:9/'
OTHER = 'http://127.0.0.1:9/admin'
AFTER = 'after-leaving-approved-page'


class Mouse:
    def __init__(self, page):
        self.page = page

    async def move(self, *args, **kwargs):
        pass

    async def click(self, *args, **kwargs):
        self.page.clicked = True
        self.page.url = OTHER

    async def dblclick(self, *args, **kwargs):
        pass

    async def down(self):
        pass

    async def up(self):
        pass

    async def wheel(self, *args, **kwargs):
        pass


class Keyboard:
    def __init__(self, page):
        self.page = page

    async def insert_text(self, text):
        self.page.typed.append(text)

    async def press(self, keys):
        pass


class Page:
    def __init__(self):
        self.url = URL
        self.typed = []
        self.clicked = False
        self.mouse = Mouse(self)
        self.keyboard = Keyboard(self)

    async def screenshot(self, path=None, full_page=False):
        return b'\x89PNG\r\n\x1a\n'

    async def evaluate(self, script, arg=None):
        return False

    def on(self, name, handler):
        pass

    def remove_listener(self, name, handler):
        pass

    def is_closed(self):
        return False


class Operator:
    def __init__(self):
        self.turn = 0

    async def create(self, **request):
        self.turn += 1
        if self.turn == 1:
            return {'id': 'r1', 'usage': {}, 'output': [{
                'type': 'computer_call', 'call_id': 'c1',
                'actions': [{'type': 'click', 'button': 'left', 'x': 1, 'y': 1},
                            {'type': 'type', 'text': AFTER}],
                'pending_safety_checks': [{'code': CONFIRM}]}]}
        return {'id': 'r2', 'usage': {}, 'output': [{
            'type': 'message', 'content': [{'type': 'output_text', 'text': 'done'}]}]}


def receipt():
    return {'marker': 'M', 'steps': [], 'model_calls': {'planner': 0, 'operator': 0},
            'usage': {'planner': empty_usage(), 'operator': empty_usage()}}


async def main():
    page = Page()
    data = receipt()
    driver = Driver(page, URL, Path('.'), data, lambda event: None)
    config = SimpleNamespace(model='muse-spark-1.3', approve_confirmations=True,
                             max_steps=25, timeout_s=180)
    try:
        await operate(Operator().create, driver, 'task', b'png', data, config)
    except Exception:
        pass
    assert page.clicked
    assert AFTER not in page.typed


if __name__ == '__main__':
    asyncio.run(main())
    print('PASS approved actions stop after the entry page is left')
