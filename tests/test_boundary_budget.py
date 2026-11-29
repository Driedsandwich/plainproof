"""A source receipt must not raise the caller's replay step budget."""
import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import patch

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

import asyncio
from plainproof.repair import repair
from plainproof.runner import Config

BUDGET = 5
RECEIPT_STEPS = 100


class Fixer:
    async def propose(self, context, png, app_dir, out, record):
        return {'diagnosis': 'd', 'risk': 'r',
                'edits': [{'path': 'index.html', 'find': '<title>', 'replace': '<title>fixed '}]}


def make_source(root):
    app = root / 'app'
    app.mkdir()
    (app / 'index.html').write_text('<html><head><title>x</title></head></html>', encoding='utf-8')
    source = root / 'source'
    (source / 'shots').mkdir(parents=True)
    (source / 'shots' / 'fail.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    plan = {'agent_task': 'Type {MARKER}.', 'checks': [
        {'id': 'c', 'kind': 'text_visible', 'text': 'x', 'when': 'end'}]}
    receipt = {
        'format_version': 1, 'verdict': 'FAIL', 'requirement': 'show x',
        'resolved_plan': plan,
        'steps': [{'executed': []} for _ in range(RECEIPT_STEPS)],
        'check_results': [{'passed': False, 'screenshot': 'shots/fail.png'}],
        'checkpoints': [{'screenshot': 'shots/fail.png'}],
    }
    (source / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
    return app, source


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app, source = make_source(root)
        seen = {}

        async def fake_replay(receipt_dir, config, on_event=None):
            seen['max_steps'] = config.max_steps
            return {'verdict': 'PASS', 'checkpoints': []}

        with patch('plainproof.repair.replay', fake_replay):
            result = await repair(
                source,
                Config(out=str(root / 'out'), app_dir=str(app), max_steps=BUDGET,
                       timeout_s=60, mock=True),
                fixer_impl=Fixer())
    if seen:
        assert seen['max_steps'] <= BUDGET, seen
    else:
        assert result['verdict'] == 'REPAIR_REJECTED', result


if __name__ == '__main__':
    asyncio.run(main())
    print('PASS source receipt cannot raise the replay step budget')
