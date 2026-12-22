"""A hung browser close or an interrupted run must still leave a receipt."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from plainproof import agent, replay as replay_module, runner
from plainproof.runner import Config, run

APP = Path(__file__).resolve().parents[1] / 'demo_app' / 'correct'

PLAN = {'agent_task': 'Add an item.', 'checks': [
    {'id': 'list', 'when': 'end', 'kind': 'text_visible', 'text': 'Items'}]}


@asynccontextmanager
async def no_playwright():
    yield object()


class FakeDriver:
    def __init__(self, page, url, out, receipt, emit):
        self.receipt, self.out = receipt, out

    async def screenshot(self, name):
        (self.out / 'shots' / f'{name}.png').write_bytes(b'')
        return f'shots/{name}.png', b''

    async def checkpoint(self, source):
        self.receipt['checkpoints'].append(
            {'id': source, 'source': source, 'page_text': 'Items',
             'screenshot': (await self.screenshot('end'))[0]})

    async def reload(self, source):
        await self.checkpoint(source)


class InterruptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.browser, self.page = AsyncMock(), AsyncMock()
        self.page.on = lambda *args: None
        for module in (runner, replay_module):
            for name, value in (('async_playwright', no_playwright), ('Driver', FakeDriver),
                                ('sandbox', AsyncMock(return_value=(self.browser, self.page)))):
                patcher = patch.object(module, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)

    def config(self, name):
        return Config(out=str(self.root / name), app_dir=str(APP), requirement='Adding an item shows it.', mock=True)

    async def hang(self):
        await asyncio.sleep(30)

    def source(self):
        receipt = runner.new_receipt(self.config('source'))
        receipt.update(resolved_plan=PLAN, verdict='INCONCLUSIVE',
                       stop_reason='model_finished')
        folder = self.root / 'source'
        folder.mkdir()
        (folder / 'receipt.json').write_text(json.dumps(receipt))
        return folder

    async def bounded(self, work):
        self.browser.close.side_effect = self.hang
        started = time.monotonic()
        with patch.object(runner, 'CLOSE_GRACE_S', .05, create=True):
            result = await asyncio.wait_for(work, 5)
        self.assertLess(time.monotonic() - started, 4)
        return result

    async def test_hung_close_does_not_hold_back_a_run(self):
        with patch.object(runner, 'operate', AsyncMock(return_value='model_finished')):
            result = await self.bounded(run(self.config('run')))
        self.assertEqual(result['stop_reason'], 'model_finished')
        self.assertTrue((self.root / 'run' / 'receipt.json').is_file())

    async def test_hung_close_does_not_hold_back_a_replay(self):
        result = await self.bounded(replay_module.replay(self.source(), self.config('replay')))
        self.assertEqual(result['stop_reason'], 'model_finished')
        self.assertTrue((self.root / 'replay' / 'receipt.json').is_file())

    async def test_hung_step_screenshot_does_not_hold_back_a_replay(self):
        folder = self.source()
        receipt = json.loads((folder / 'receipt.json').read_text())
        receipt['steps'] = [{'executed': [{'type': 'wait'}]}]
        (folder / 'receipt.json').write_text(json.dumps(receipt))
        config = self.config('replay')
        config.timeout_s = .1
        shot = FakeDriver.screenshot

        async def screenshot(driver, name):
            if name == 'replay':
                await self.hang()
            return await shot(driver, name)

        async def batch(*args):
            await self.hang()

        with patch.object(agent, 'SETTLE_GRACE_S', .05, create=True), \
                patch.object(FakeDriver, 'screenshot', screenshot), \
                patch.object(replay_module, 'execute_batch', batch):
            result = await self.bounded(replay_module.replay(folder, config))
        self.assertEqual(result['stop_reason'], 'timeout')
        self.assertTrue((self.root / 'replay' / 'receipt.json').is_file())

    async def interrupt(self, work, name):
        started = asyncio.Event()

        async def operate(*args):
            started.set()
            await self.hang()

        with patch.object(runner, 'operate', operate), patch.object(FakeDriver, 'reload', operate):
            task = asyncio.create_task(work)
            await asyncio.wait_for(started.wait(), 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.browser.close.assert_awaited()
        saved = json.loads((self.root / name / 'receipt.json').read_text())
        self.assertEqual((saved['stop_reason'], saved['verdict']), ('cancelled', 'INCONCLUSIVE'))

    async def test_an_interrupted_run_leaves_an_inconclusive_receipt(self):
        await self.interrupt(run(self.config('run')), 'run')

    async def test_an_interrupted_replay_leaves_an_inconclusive_receipt(self):
        await self.interrupt(replay_module.replay(self.source(), self.config('replay')), 'replay')


if __name__ == '__main__':
    unittest.main()
