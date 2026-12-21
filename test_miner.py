import unittest
from unittest.mock import AsyncMock, Mock, patch
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic

from miner import Kick, KickError, ConnectionLost, Miner, channel, campaigns

NOW = datetime.now(timezone.utc)
RAW = dict(id="c1", name="Spring", category=dict(name="Rust", slug="rust"),
           starts_at=(NOW-timedelta(days=1)).isoformat(), ends_at=(NOW+timedelta(days=1)).isoformat(),
           channels=[{"slug": "one"}, {"slug": "two"}],
           rewards=[dict(id="r1", name="Box", required_units=60),
                    dict(id="r2", name="Door", required_units=120)])
STATE = dict(id="c1", progress_units=70, rewards=[dict(id="r1", claimed=False)])
CAMPAIGN = campaigns([RAW], [STATE])["c1"]


class ModelTests(unittest.TestCase):
    def test_per_reward_progress(self):
        first, second = CAMPAIGN.rewards
        self.assertEqual(first.progress(70), (60, 100))
        self.assertEqual(second.progress(70), (70, 58))
        self.assertEqual(second.progress(119), (119, 99))
        self.assertEqual(second.progress(0), (0, 0))
        self.assertEqual(replace(second, claimed=True).progress(0), (120, 100))
        self.assertIn("58% • 70/120 min", CAMPAIGN.summary)

    def test_merge_and_sort(self):
        sooner = dict(RAW, id="c2", ends_at=(NOW+timedelta(minutes=30)).isoformat())
        items = campaigns([RAW, sooner], [STATE])
        self.assertEqual(list(items), ["c2", "c1"])
        self.assertEqual(items["c2"].minutes, 0)
        self.assertEqual(CAMPAIGN.goal, 120)
        self.assertEqual([r.id for r in CAMPAIGN.ready], ["r1"])
        self.assertFalse(CAMPAIGN.complete)

    def test_inactive(self):
        for changes in (dict(ends_at=NOW.isoformat()), dict(starts_at=RAW["ends_at"]),
                        dict(status="expired"), dict(rule={"id": 3}), dict(rewards=[]),
                        dict(channels=[dict(slug="bad/url")])):
            self.assertFalse(campaigns([dict(RAW, **changes)], [], NOW))

    def test_channels(self):
        self.assertTrue(CAMPAIGN.accepts("one"))
        self.assertFalse(CAMPAIGN.accepts("other"))
        self.assertTrue(replace(CAMPAIGN, allowed=()).accepts("other"))
        self.assertEqual(channel("https://kick.com/ONE/?test"), "one")
        for value in ("https://kick.com.evil/one", "https://kick.com/a/videos",
                      "https://other.invalid/b", "drops", "../evil", "api"):
            self.assertFalse(channel(value))


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_field_uses_campaign_category(self):
        catalog = dict(RAW, channels=[], category=dict(id=13, slug="rust", name="Rust"))
        campaign = campaigns([catalog], [STATE])["c1"]
        k = Kick()
        k.play = AsyncMock()
        k.playing = AsyncMock(return_value=True)
        k.request = AsyncMock(return_value=[
            {"slug": "other-game", "categories": [{"id": 15}], "drops": True},
            {"slug": "another", "categories": [{"slug": "rust"}]},
            {"slug": "oilrats", "categories": [{"id": 13}], "drops": True},
            {"slug": "oilrats", "categories": [{"id": 13}]},
        ])
        m = Miner(k, Mock())
        await m.tick(campaign, "")
        k.request.assert_awaited_once_with("directory", 13)
        k.play.assert_awaited_once_with("oilrats")
        self.assertEqual(m.current, "oilrats")

    async def test_delayed_category_page(self):
        k = Kick()
        k.request = AsyncMock(return_value=[])
        tab = AsyncMock()
        k.browser = AsyncMock()
        k.browser.get.return_value = tab
        urls = ["https://kick.com/oilrats", "https://kick.com/oilrats", "https://kick.com/events"]
        tab.evaluate.side_effect = [["https://kick.com/browse"], [], urls, urls]
        with patch("miner.asyncio.sleep", new=AsyncMock()):
            found = await k.discover(replace(CAMPAIGN, allowed=(), category_id=13))
        self.assertEqual(found, ["oilrats"])
        k.browser.get.assert_awaited_once_with("https://kick.com/category/rust", new_tab=True)
        tab.close.assert_awaited_once()

    async def test_restricted_does_not_search_directory(self):
        k = Kick()
        k.request = AsyncMock()
        self.assertEqual(await k.discover(CAMPAIGN), ["one", "two"])
        k.request.assert_not_awaited()

    async def test_network_failure_is_distinct_from_authentication(self):
        k = Kick()
        k.page = AsyncMock()
        for error, kind in [("network", ConnectionLost), (503, ConnectionLost),
                            (401, KickError), (403, KickError)]:
            k.page.evaluate.return_value = {"error": error}
            with self.assertRaises(kind):
                await k.request("progress")

    async def test_video_network_error(self):
        k = Kick()
        k.player = AsyncMock()
        k.browser = Mock(tabs=[k.player])
        k.player.evaluate.return_value = "error2"
        with self.assertRaises(ConnectionLost):
            await k.playing("one")

    def setUp(self):
        self.kick = AsyncMock(spec=Kick)
        self.kick.discover.return_value = ["one", "two"]
        self.kick.live.return_value = True
        self.kick.playing.return_value = True
        self.miner = Miner(self.kick, Mock())

    async def test_switch(self):
        await self.miner.tick(CAMPAIGN, "unrelated")
        self.assertEqual(self.miner.current, "one")
        self.kick.live.side_effect = [False, True]
        await self.miner.tick(CAMPAIGN)
        self.assertEqual(self.miner.current, "two")
        self.kick.stop_player.assert_awaited_once()

    async def test_buffering_recovers_before_reporting_success(self):
        self.kick.player_error = "buffering"
        self.kick.playing.side_effect = [False, True]
        with patch("miner.monotonic", side_effect=range(0, 1000, 20)):
            await self.miner.tick(CAMPAIGN)
        self.kick.recover.assert_awaited_once_with("one")
        self.assertEqual(self.miner.current, "one")

    async def test_buffering_switches_channel(self):
        self.kick.player_error = "stuck"
        self.kick.playing.side_effect = [False, False, True]
        with patch("miner.monotonic", side_effect=range(0, 1000, 20)):
            await self.miner.tick(CAMPAIGN)
        self.kick.recover.assert_awaited_once_with("one")
        self.assertEqual(self.miner.current, "two")

    async def test_stalled(self):
        await self.miner.tick(CAMPAIGN)
        self.miner.last_change = monotonic() - 490
        await self.miner.tick(CAMPAIGN)
        self.assertEqual(self.miner.current, "two")

    async def test_server_progress_resets_stall(self):
        await self.miner.tick(CAMPAIGN)
        self.miner.last_change = monotonic() - 490
        await self.miner.tick(replace(CAMPAIGN, minutes=72))
        self.assertEqual(self.miner.current, "one")

    async def test_only_earned_once_and_confirmed(self):
        await self.miner.claim(CAMPAIGN)
        await self.miner.claim(CAMPAIGN)
        self.kick.request.assert_awaited_once_with("claim", {"campaign_id":"c1", "reward_id":"r1"})
        confirmed = dict(STATE, rewards=[dict(id="r1", claimed=True)])
        await self.miner.claim(campaigns([RAW], [confirmed])["c1"])
        self.assertEqual(self.miner.pending, set())
        self.kick.request.assert_awaited_once()

    async def test_complete(self):
        await self.miner.tick(replace(CAMPAIGN, minutes=120))
        self.kick.stop_player.assert_awaited_once()
        self.kick.play.assert_not_awaited()

    async def test_unlinked(self):
        item = dict(RAW, connect_url="https://example.org")
        state = dict(STATE, user_app_connected=False)
        with self.assertRaises(KickError):
            await self.miner.claim(campaigns([item], [state])["c1"])
        self.kick.request.assert_not_awaited()

    async def test_rate_limit(self):
        k = Kick()
        k.page = AsyncMock()
        k.page.evaluate.return_value = {"error": 429}
        for _ in range(2):
            with self.assertRaises(KickError):
                await k.request("progress")
        k.page.evaluate.assert_awaited_once()


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_restart_after_disconnect(self):
        import tkinter as tk
        from app import App
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root)
        k = Kick()
        app.kick = app.miner.kick = k
        k.browser = AsyncMock()
        previous = k.browser
        k.page = Mock()
        k.player = Mock()
        k.open = AsyncMock()
        k.load = AsyncMock(side_effect=[ConnectionLost("offline"), {"c1": CAMPAIGN}])
        k.live = AsyncMock(return_value=True)
        k.play = AsyncMock()
        k.playing = AsyncMock(return_value=True)
        k.request = AsyncMock()
        app.preferred = app.miner.current = "one"
        app.queue = ["c1"]
        await app.run_action(app.check)
        previous.stop.assert_awaited_once()
        self.assertIsNone(k.player)
        self.assertFalse(app.miner.current)
        self.assertEqual(app.queue, ["c1"])
        self.assertGreater(app.next_check, monotonic())
        await app.run_action(app.check)
        k.open.assert_awaited_once()
        k.play.assert_awaited_once_with("one")
        self.assertEqual(app.restarts, 0)
        self.assertEqual(app.miner.current, "one")

    async def test_queue_and_stop(self):
        import tkinter as tk
        from app import App
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root)
        k = AsyncMock(spec=Kick)
        app.kick = app.miner.kick = k
        k.page = Mock()
        k.visible = True
        await app.background()
        k.close.assert_awaited_once()
        self.assertFalse(k.open.await_args.kwargs.get("visible", False))
        k.visible = False
        k.load.return_value = {"c1": CAMPAIGN, "c2": replace(CAMPAIGN, id="c2")}
        k.discover.return_value = ["one"]
        k.live.return_value = True
        app.items = k.load.return_value
        app.render()
        app.table.selection_set("c1", "c2")
        root.update()
        self.assertEqual(app.loot.item(app.loot.get_children()[1], 'values')[1:3],
                         ("58%", "70 / 120 min"))
        app.start()
        await app.check()
        self.assertEqual(k.request.await_count, 1)
        k.play.assert_awaited_once()
        rewards = tuple(replace(r, claimed=True) for r in CAMPAIGN.rewards)
        k.load.return_value["c1"] = replace(CAMPAIGN, minutes=120, rewards=rewards)
        app.next_sync = 0
        await app.check()
        self.assertEqual(app.queue, ["c2"])
        app.cancel()
        await app.job
        self.assertFalse(app.queue)
        self.assertFalse(app.miner.current)


if __name__ == "__main__":
    unittest.main()
