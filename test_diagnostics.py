import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from diagnostics import configure, debug, describe_error, span
from miner import Kick


class ProtocolException(Exception):
    pass


class DebugTests(unittest.TestCase):
    def test_log_is_bounded_and_excludes_exception_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = configure(Path(tmp))
            handler = debug.handlers[-1]
            try:
                self.assertEqual(handler.backupCount, 3)
                self.assertGreater(handler.maxBytes, 0)
                with self.assertRaises(ProtocolException):
                    with span("Inventory", 22):
                        raise ProtocolException("Execution context was destroyed -32000 token=not-for-log")
                text = path.read_text(encoding="utf-8")
                self.assertIn("ProtocolException", text)
                self.assertIn("execution context was destroyed", text)
                self.assertIn("CDP=-32000", text)
                self.assertIn("test_diagnostics.py:", text)
                self.assertIn("22s", text)
                self.assertNotIn("not-for-log", text)
            finally:
                debug.removeHandler(handler)
                handler.close()

    def test_cause(self):
        exc = ConnectionError("private data")
        exc.__cause__ = asyncio.TimeoutError()
        result = describe_error(exc)
        self.assertIn("TimeoutError", result)
        self.assertNotIn("private data", result)


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_while_inventory_context_changes(self):
        k = Kick()
        k.page = AsyncMock()
        k.page.evaluate.side_effect = [
            ProtocolException("Execution context was destroyed"),
            ["https://kick.com", "interactive", True, 1], 2,
            ["https://kick.com", "complete", True, 2], 2,
        ]
        with patch("miner.asyncio.sleep", new=AsyncMock()):
            await k.wait_for_inventory()
        self.assertEqual(k.page.evaluate.await_count, 5)

    async def test_get_recovers_without_interrupting_stream(self):
        for error in (asyncio.TimeoutError(), ProtocolException("session closed")):
            k = Kick()
            k.browser = AsyncMock()
            previous = k.page = AsyncMock()
            previous.evaluate.side_effect = error
            k.player = AsyncMock()
            replacement = k.browser.get.return_value
            replacement.evaluate.side_effect = [
                ["https://kick.com", "complete", True, 9], 9, {"data": ["ok"]},
            ]
            with patch("miner.asyncio.sleep", new=AsyncMock()):
                self.assertEqual(await k.request("progress"), ["ok"])
            previous.close.assert_awaited_once()
            k.player.activate.assert_awaited_once()
            k.player.close.assert_not_awaited()
            k.browser.stop.assert_not_awaited()

    async def test_no_blind_claim_retry(self):
        k = Kick()
        k.browser = AsyncMock()
        k.page = AsyncMock()
        k.page.evaluate.side_effect = ProtocolException("session closed")
        with self.assertRaises(ProtocolException):
            await k.request("claim", {"reward_id": "test"})
        k.page.evaluate.assert_awaited_once()
        k.browser.get.assert_not_awaited()

    async def test_second_failure_reaches_restart(self):
        k = Kick()
        k.browser = Mock()
        k.replace_inventory = AsyncMock()
        k.page = AsyncMock()
        k.page.evaluate.side_effect = asyncio.TimeoutError()
        with self.assertRaises(asyncio.TimeoutError):
            await k.request("live", "one")
        self.assertEqual(k.page.evaluate.await_count, 2)
        k.replace_inventory.assert_awaited_once()
