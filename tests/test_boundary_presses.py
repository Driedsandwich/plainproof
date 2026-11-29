"""Driver keypress boundary tests without a browser."""
import importlib.util
import sys
import types
import unittest
from base64 import b64decode
from pathlib import Path
from unittest.mock import AsyncMock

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

from plainproof.agent import Driver
from plainproof.runner import Config, new_receipt

WORKSPACE = Path(__file__).resolve().parents[1]
ENTRY_URL = 'http://127.0.0.1:9/'
PNG = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNg'
                'YGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC')
TYPING_ERROR = '^Typed text must be the run marker$'


class Keyboard:
    def __init__(self):
        self.pressed = []

    async def press(self, keys):
        self.pressed.append(keys)


class Page:
    def __init__(self):
        self.url = ENTRY_URL
        self.keyboard = Keyboard()
        self.reload = AsyncMock()

    async def evaluate(self, script):
        return 'Ready'

    async def screenshot(self, path=None, full_page=False):
        return PNG


class DriverKeyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.page = Page()
        receipt = new_receipt(Config(out=str(WORKSPACE), mock=True))
        self.driver = Driver(self.page, ENTRY_URL, WORKSPACE, receipt, lambda event: None)

    async def assert_refused(self, keys):
        with self.assertRaisesRegex(ValueError, TYPING_ERROR):
            await self.driver.execute({'type': 'keypress', 'keys': keys})

        self.assertEqual(self.page.keyboard.pressed, [])

    async def assert_pressed(self, keys, expected):
        await self.driver.execute({'type': 'keypress', 'keys': keys})

        self.assertEqual(self.page.keyboard.pressed, [expected])
        self.page.reload.assert_not_called()

    async def assert_reloaded(self, keys):
        await self.driver.execute({'type': 'keypress', 'keys': keys})

        self.page.reload.assert_awaited_once_with(wait_until='load')
        self.assertEqual(self.page.keyboard.pressed, [])

    async def test_unit_keys_rejects_key_a(self):
        await self.assert_refused(['KeyA'])

    async def test_unit_keys_rejects_digit_1(self):
        await self.assert_refused(['Digit1'])

    async def test_unit_keys_rejects_minus(self):
        await self.assert_refused(['Minus'])

    async def test_unit_keys_rejects_shift_key_b(self):
        await self.assert_refused(['SHIFT', 'KeyB'])

    async def test_unit_keys_rejects_alt_key_a(self):
        await self.assert_refused(['ALT', 'KeyA'])

    async def test_unit_keys_rejects_numpad_5(self):
        await self.assert_refused(['Numpad5'])

    async def test_unit_keys_allows_enter(self):
        await self.assert_pressed(['ENTER'], 'Enter')

    async def test_unit_keys_allows_tab(self):
        await self.assert_pressed(['Tab'], 'Tab')

    async def test_unit_keys_allows_shift_tab(self):
        await self.assert_pressed(['SHIFT', 'Tab'], 'Shift+Tab')

    async def test_unit_keys_allows_escape(self):
        await self.assert_pressed(['ESC'], 'Escape')

    async def test_unit_keys_allows_backspace(self):
        await self.assert_pressed(['Backspace'], 'Backspace')

    async def test_unit_keys_allows_arrow_down(self):
        await self.assert_pressed(['ArrowDown'], 'ArrowDown')

    async def test_unit_keys_allows_page_down(self):
        await self.assert_pressed(['PageDown'], 'PageDown')

    async def test_unit_keys_allows_f2(self):
        await self.assert_pressed(['F2'], 'F2')

    async def test_unit_keys_allows_space(self):
        await self.assert_pressed(['SPACE'], 'Space')

    async def test_unit_keys_allows_control_a(self):
        await self.assert_pressed(['CTRL', 'a'], 'Control+a')

    async def test_unit_keys_allows_meta_key_r(self):
        await self.assert_pressed(['CMD', 'KeyR'], 'Meta+KeyR')

    async def test_unit_keys_reloads_with_f5(self):
        await self.assert_reloaded(['F5'])

    async def test_unit_keys_reloads_with_control_r(self):
        await self.assert_reloaded(['CTRL', 'R'])

    async def test_unit_keys_reloads_with_meta_r(self):
        await self.assert_reloaded(['CMD', 'R'])
