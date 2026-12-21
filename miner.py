"""Kick Drops campaign and playback logic. Times come from Kick, never a local timer."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from diagnostics import debug, describe_error, span

HOME = "https://kick.com"
INVENTORY = HOME + "/drops/inventory"
CAMPAIGNS = HOME + "/drops/all-campaigns"
SLUG = re.compile(r"[a-z0-9_-]{1,80}")
RESERVED = {"drops", "categories", "category", "settings", "search", "following",
            "browse", "events", "clips", "videos", "api", "dashboard", "login", "shop"}


class KickError(Exception):
    pass


class ConnectionLost(ConnectionError):
    """The browser or Kick connection needs to be reopened."""


class BrowserStartError(KickError):
    """Do not keep launching a browser that Windows cannot start."""


def protocol_error(exc):
    return type(exc).__name__ == "ProtocolException"


def failure_label(exc):
    # Never include arbitrary browser exception messages (may contain URLs or tokens).
    if protocol_error(exc):
        message = str(exc).casefold()
        for part, label in (
            ("context", "the page execution context changed"),
            ("navigat", "the page reloaded"),
            ("session", "the browser disconnected"),
            ("target", "the tab is no longer available"),
            ("closed", "the connection closed"),
            ("javascript", "page script error"),
        ):
            if part in message:
                return f"ProtocolException – {label}"
    return type(exc).__name__


@contextmanager
def external_browser_environment():
    # PyInstaller's DLL directory is inherited by external applications on Windows.
    bundle = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or not bundle:
        yield
        return
    import ctypes
    set_dir = ctypes.windll.kernel32.SetDllDirectoryW
    set_dir.argtypes = [ctypes.c_wchar_p]
    original = os.environ.get("PATH", "")
    if not set_dir(None):
        raise ctypes.WinError()
    try:
        os.environ["PATH"] = os.pathsep.join(
            p for p in original.split(os.pathsep)
            if not p.strip('"').lower().startswith(bundle.lower()))
        yield
    finally:
        os.environ["PATH"] = original
        set_dir(bundle)


def channel(value):
    name = value.strip().lower().rstrip("/")
    if name.startswith(("kick.com/", "www.kick.com/")):
        name = "https://" + name
    if "://" in name:
        url = urlsplit(name)
        if url.scheme != "https" or url.netloc not in ("kick.com", "www.kick.com"):
            return ""
        name = url.path.removeprefix("/").rstrip("/")
    return name if SLUG.fullmatch(name) and name not in RESERVED else ""


def date(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


@dataclass(frozen=True)
class Reward:
    id: str
    name: str
    minutes: int
    claimed: bool

    def progress(self, credit):
        done = self.minutes if self.claimed else max(0, min(self.minutes, credit))
        return done, 100 * done // self.minutes


@dataclass(frozen=True)
class Campaign:
    id: str
    name: str
    game: str
    category: str
    ends: datetime
    allowed: tuple[str, ...]
    minutes: int
    rewards: tuple[Reward, ...]
    needs_link: bool = False
    category_id: int = 0

    @property
    def goal(self):
        return max(r.minutes for r in self.rewards)

    @property
    def next_reward(self):
        return next((r for r in self.rewards if not r.claimed and self.minutes < r.minutes),
                    self.rewards[-1])

    @property
    def summary(self):
        reward = self.next_reward
        done, percent = reward.progress(self.minutes)
        return f"{reward.name} • {percent}% • {done}/{reward.minutes} min"

    @property
    def ready(self):
        return [r for r in self.rewards if not r.claimed and self.minutes >= r.minutes]

    @property
    def complete(self):
        return all(r.claimed or self.minutes >= r.minutes for r in self.rewards)

    def accepts(self, slug):
        return bool(channel(slug)) and (not self.allowed or slug in self.allowed)


def campaigns(catalog, progress, now=None):
    now = now or datetime.now(timezone.utc)
    by_id = {str(item.get("campaign_id") or item["id"]): item for item in progress}
    result = {}
    for item in catalog:
        try:
            end = date(item["ends_at"])
            if not date(item["starts_at"]) <= now < end:
                continue
            if item.get("status") in ("ended", "expired", "cancelled", "disabled"):
                continue
            if (item.get("rule") or {}).get("id", 1) != 1:
                continue
            group = item["category"]
            if not SLUG.fullmatch(group["slug"]):
                continue
            key = str(item["id"])
            state = by_id.get(key, {})
            earned = {str(r.get("reward_id") or r["id"]) for r in state.get("rewards", [])
                      if r.get("claimed") is True or r.get("claimed_at")}
            rewards = [Reward(str(r["id"]), r["name"], int(r["required_units"]),
                              str(r["id"]) in earned) for r in item["rewards"]
                       if int(r["required_units"]) > 0]
            raw = item.get("channels") or []
            allowed = tuple(filter(None, (channel(c["slug"]) for c in raw)))
            if not rewards or (raw and not allowed):
                continue
            linked = state.get("user_app_connected", item.get("user_app_connected"))
            needs_link = bool(state.get("connect_url") or item.get("connect_url")) and linked is False
            result[key] = Campaign(key, item["name"], group["name"], group["slug"],
                                   end, allowed, int(state.get("progress_units") or 0),
                                   tuple(sorted(rewards, key=lambda x: x.minutes)), needs_link,
                                   int(group.get("id") or 0))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return dict(sorted(result.items(), key=lambda pair: pair[1].ends))


# The authenticated request stays in the Kick page. Never return credentials,
# cookies, or private player URLs to the desktop process.
REQUEST = r"""
async ({action, arg}) => {
  if (location.origin !== "https://kick.com") return {error: "origin"};
  const base = "https://web.kick.com/api/v1/drops/";
  const options = {credentials: "include", redirect: "error", cache: "no-store",
    signal: AbortSignal.timeout(15000), headers: {Accept: "application/json"}};
  let url;
  if (action === "directory") {
    url = "https://web.kick.com/api/v1/livestreams?limit=24&sort=featured&category_id=" +
          encodeURIComponent(arg);
    options.headers["x-app-platform"] = "web";
  } else if (action === "live") {
    url = "/api/v2/channels/" + encodeURIComponent(arg);
  } else {
    if (!["campaigns", "progress", "claim"].includes(action)) return {error: "action"};
    url = base + action;
    options.headers["x-app-platform"] = "web";
    if (action !== "campaigns") {
      const session = document.cookie.split(/;\s*/).find(s => s.startsWith("session_token="));
      if (session) options.headers.Authorization = "Bearer " + decodeURIComponent(session.slice(14));
    }
    if (action === "claim") {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(arg);
    }
  }
  let res;
  try { res = await fetch(url, options); }
  catch { return {error: "network"}; }
  try {
    if (!res.ok) return {error: res.status};
    if (action === "claim") return {data: true};
    const body = await res.json().catch(() => null);
    if (!body) return {error: "format"};
    if (action === "directory") {
      const data = body.data ?? body;
      const rows = data.livestreams ?? data.streams ?? data;
      if (!Array.isArray(rows)) return {error: "format"};
      return {data: rows.filter(s => s && s.is_live !== false && !s.ended_at).map(s => ({
        slug: s.channel?.slug ?? s.channel_slug ?? s.slug ?? s.channel?.user?.username,
        categories: [s.category, s.subcategory, ...(Array.isArray(s.categories) ? s.categories : [])]
          .filter(Boolean).map(c => ({id: c.id, slug: typeof c === "string" ? c : c.slug ?? c.name})),
        drops: s.drops_enabled === true || s.is_drops_enabled === true ||
               /\bdrops?\b/i.test(s.session_title ?? s.title ?? "")
      }))};
    }
    if (action === "live") {
      if (!("livestream" in body)) return {error: "format"};
      const live = body.livestream;
      if (!live || live.is_live === false) return {data: []};
      const categories = [live.category, live.subcategory, ...(Array.isArray(live.categories) ? live.categories : [])];
      return {data: categories.filter(Boolean).flatMap(c =>
        typeof c === "string" ? [c] : [c.slug, c.name, c.id]).filter(Boolean)};
    }
    if (!Array.isArray(body.data)) return {error: "format"};
    return {data: body.data};
  } catch {return {error: "format"};}
}
"""

PLAY = r"""
async () => {
  const size = v => v.clientWidth * v.clientHeight;
  const v = [...document.querySelectorAll("video")].sort((a,b) => size(b)-size(a))[0];
  if (!v) return "missing";
  if (v.error) return "error" + v.error.code;
  if (v.ended) return "ended";
  v.muted = true;
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  if (v.paused) {
    try { await Promise.race([v.play(), wait(1200)]); }
    catch(e) { return e.name === "NotAllowedError" ? "blocked" : "paused"; }
  }
  if (v.readyState < 2 || !v.videoWidth) return "buffering";
  const start = v.currentTime;
  const frames = v.getVideoPlaybackQuality?.().totalVideoFrames;
  await wait(1300);
  if (!v.isConnected || v.paused || v.error || v.ended) return "paused";
  return v.currentTime - start > 0.25 &&
    (!frames || v.getVideoPlaybackQuality().totalVideoFrames > frames) ? "playing" : "stuck";
}
"""

PLAYER_ERRORS = {
    "missing": "waiting for a video on the channel page",
    "error1": "download interrupted", "error2": "network error",
    "error3": "decoding error", "error4": "unsupported video source",
    "ended": "stream ended", "blocked": "browser blocked playback",
    "buffering": "buffering", "stuck": "video frozen", "paused": "video paused",
    "closed": "player closed", "timeout": "player not responding",
    "redirect": "redirected by Kick",
}


class Kick:
    def __init__(self):
        self.browser = self.page = self.player = None
        self.catalog = []
        self.refresh_at = 0
        self.blocked_until = 0
        self.visible = False
        self.player_error = ""
        self.directory_live = {}
        self.browser_choice = "auto"
        self.engine = ""
        self.operation = "Browser"
        self.log = lambda message: None

    async def open(self, profile: Path, *, visible=False, test=False):
        import zendriver
        self.operation = "Starting browser"
        options = ("msedge", "chrome") if self.browser_choice == "auto" else (self.browser_choice,)
        if self.engine == "chrome" and self.browser_choice == "auto":
            options = ("chrome", "msedge")
        for browser in options:
            try:
                config = zendriver.Config(browser=browser, user_data_dir=str(profile / browser),
                                          browser_args=["--mute-audio", "--window-size=1280,800"],
                                          headless=not visible, browser_connection_max_tries=30)
                # Retain Chromium's site isolation, origin checks and password store.
                config._default_browser_args = [
                    arg for arg in config._default_browser_args
                    if not arg.startswith(("--disable-features=", "--remote-allow-origins=",
                                           "--password-store="))
                ]
                with span(f"Starting browser {browser} visible={visible}"), external_browser_environment():
                    self.browser = await zendriver.start(config=config)
                self.engine = browser
                self.visible = visible
                break
            except Exception as exc:
                if browser == options[-1]:
                    raise BrowserStartError("Could not start the browser. Choose another browser and sign in.") from exc
        self.operation = "Opening inventory"
        with span(self.operation, 20):
            self.page = await asyncio.wait_for(self.browser.get(
                "data:text/html,<title>Kick test</title>" if test else INVENTORY), 20)
        if not visible and not test:
            await self.wait_for_inventory()
        self.refresh_at = 0

    async def wait_for_inventory(self):
        """A committed navigation can still have an invalid JavaScript context."""
        self.operation = "Loading inventory"
        deadline = monotonic() + 16
        debug.debug("START %s | timeout=16s", self.operation)
        last_error = "still loading"
        while monotonic() < deadline:
            try:
                state = await asyncio.wait_for(self.page.evaluate(
                    """[location.origin, document.readyState, !!document.body,
                        Math.round(performance.timeOrigin)]"""), 3)
                if (isinstance(state, list) and len(state) == 4 and state[0] == HOME
                        and state[1] in ("interactive", "complete") and state[2]):
                    # Check again after redirects and initial client-side navigation.
                    await asyncio.sleep(.5)
                    stamp = await asyncio.wait_for(self.page.evaluate(
                        "Math.round(performance.timeOrigin)"), 3)
                    if stamp == state[3]:
                        debug.debug("OK Inventory ready | %.2fs", monotonic() - deadline + 16)
                        return
            except Exception as exc:
                if not (protocol_error(exc) or isinstance(exc, asyncio.TimeoutError)):
                    raise
                last_error = failure_label(exc)
                debug.warning("Inventory not ready | %s", describe_error(exc))
            await asyncio.sleep(.4)
        raise ConnectionLost(f"Could not load inventory – {last_error}.")

    async def replace_inventory(self):
        """Keep the live player running if only the inventory tab has stalled."""
        self.operation = "Replacing inventory tab"
        previous = self.page
        with span(self.operation, 18):
            self.page = await asyncio.wait_for(self.browser.get(INVENTORY, new_tab=True), 18)
        await self.wait_for_inventory()
        if previous is not None and previous is not self.page:
            try:
                await asyncio.wait_for(previous.close(), 3)
            except Exception:
                self.log("The old inventory tab stopped responding.")
        if self.player is not None and not self.visible:
            await asyncio.wait_for(self.player.activate(), 4)

    async def close(self):
        browser = self.browser
        self.browser = self.page = self.player = None
        self.directory_live.clear()
        if browser:
            with span("Closing browser", 10):
                await asyncio.wait_for(browser.stop(), 10)

    async def request(self, action, arg=None):
        label = {"live": "Channel status", "directory": "Category search",
                 "progress": "Drop progress", "campaigns": "Campaign list",
                 "claim": "Claim reward"}[action]
        for attempt in range(2):
            self.operation = label
            try:
                with span(f"{label} [/{action}] attempt={attempt+1}", 22):
                    return await self._request(action, arg)
            except Exception as exc:
                # Do not repeat a POST if its response was lost. The next sync
                # checks the server's claim status before another attempt.
                if (attempt or action == "claim" or self.visible or self.browser is None
                        or not (protocol_error(exc) or isinstance(exc, asyncio.TimeoutError))):
                    raise
                self.log(f"{label} • {failure_label(exc)} • Retrying in a new inventory tab.")
                with span("Recovering with a new inventory tab"):
                    await self.replace_inventory()

    async def _request(self, action, arg):
        if monotonic() < self.blocked_until:
            raise KickError("Kick is limiting requests. Retrying later.")
        payload = json.dumps(dict(action=action, arg=arg))
        answer = await asyncio.wait_for(
            self.page.evaluate(f"({REQUEST})({payload})", await_promise=True), 22)
        code = answer.get("error")
        if code:
            safe_code = code if isinstance(code, int) or code in ("network", "origin", "format") else "other"
            debug.warning("Kick response | operation=%s error=%s", action, safe_code)
        if code == "origin":
            if not self.visible:
                raise ConnectionLost("Kick did not load.")
            raise KickError("Open kick.com/drops/inventory in the first browser tab.")
        if code == "network" or code == 408 or (isinstance(code, int) and code >= 500):
            raise ConnectionLost(f"Kick /{action} – connection error ({code}).")
        if code == 401:
            raise KickError("Click Sign in. After signing in, click Refresh.")
        if code == 403:
            raise KickError("Kick denied access. Check your sign-in and linked game account.")
        if code == 429:
            self.blocked_until = monotonic() + 300
            raise KickError("Too many requests. Waiting five minutes.")
        if action == "live" and code == 404:
            return []
        if code:
            raise KickError(f"Kick /{action} – request failed ({code}).")
        return answer["data"]

    async def load(self, force=False):
        if force or not self.catalog or monotonic() >= self.refresh_at:
            self.catalog = await self.request("campaigns")
            self.refresh_at = monotonic() + 600
        return campaigns(self.catalog, await self.request("progress"))

    async def discover(self, campaign):
        if campaign.allowed:
            return list(campaign.allowed)
        directory_error = None
        self.directory_live.clear()
        if campaign.category_id:
            try:
                rows = await self.request("directory", campaign.category_id)
            except KickError:
                if self.blocked_until > monotonic():
                    raise
                rows = []
            except ConnectionLost as exc:
                # The category page can still work if only the directory API is unavailable.
                directory_error = exc
                rows = []
            verified, unknown = [], []
            for row in sorted(rows, key=lambda item: not item.get("drops")):
                slug = channel(str(row.get("slug") or ""))
                if not slug:
                    continue
                categories = row.get("categories") or []
                if not categories:
                    unknown.append(slug)
                elif any(str(c.get("id")) == str(campaign.category_id) or
                         str(c.get("slug")).lower() in (campaign.category, campaign.game.lower())
                         for c in categories):
                    verified.append(slug)
                    self.directory_live[campaign.category, slug] = monotonic() + 20
            if verified or unknown:
                return list(dict.fromkeys(verified + unknown))
        self.operation = "Opening category page"
        tab = await asyncio.wait_for(
            self.browser.get(f"{HOME}/category/{campaign.category}", new_tab=True), 15)
        try:
            slugs = []
            for poll in range(10):
                await asyncio.sleep(1)
                urls = await asyncio.wait_for(tab.evaluate("""(() => {
                    const area = document.querySelector('main, [role="main"]') || document;
                    return [...area.querySelectorAll('a[href]')]
                        .filter(a => !a.closest('aside, nav, header, footer'))
                        .map(a => a.href);
                })()"""), 5)
                candidates = list(dict.fromkeys(filter(None, map(channel, urls))))
                if candidates and candidates == slugs and poll >= 3:
                    break
                slugs = candidates
            if not slugs and directory_error:
                raise directory_error
            return slugs
        finally:
            await asyncio.wait_for(tab.close(), 5)

    async def live(self, slug, campaign):
        if self.directory_live.pop((campaign.category, slug), 0) > monotonic():
            return True
        categories = await self.request("live", slug)
        return any(str(c).lower() in (campaign.category, campaign.game.lower())
                   or (campaign.category_id and str(c) == str(campaign.category_id))
                   for c in categories)

    async def play(self, slug):
        await self.stop_player()
        self.operation = f"Opening stream – {slug}"
        with span(self.operation, 15):
            self.player = await asyncio.wait_for(self.browser.get(f"{HOME}/{slug}", new_tab=True), 15)

    async def playing(self, slug):
        self.operation = f"Checking playback – {slug}"
        if self.player is None or self.player not in self.browser.tabs:
            self.player_error = PLAYER_ERRORS["closed"]
            return False
        script = f"""location.origin === 'https://kick.com' &&
            location.pathname.toLowerCase().replace(/\\/$/, '') === {json.dumps('/' + slug)}
            ? ({PLAY})() : 'redirect'"""
        try:
            with span(self.operation, 6):
                result = await asyncio.wait_for(self.player.evaluate(script, await_promise=True), 6)
                debug.debug("Player | state=%s", result if result in PLAYER_ERRORS or result == "playing" else "unknown")
        except asyncio.TimeoutError as exc:
            raise ConnectionLost("The player stopped responding.") from exc
        except Exception as exc:
            if not protocol_error(exc):
                raise
            self.player_error = failure_label(exc)
            return False
        if result == "error2":
            raise ConnectionLost("A network error interrupted the stream.")
        self.player_error = PLAYER_ERRORS.get(result, "")
        return result == "playing"

    async def recover(self, slug):
        self.operation = f"Reloading video – {slug}"
        if self.player is None or self.player not in self.browser.tabs:
            await self.play(slug)
        else:
            with span(self.operation, 8):
                await asyncio.wait_for(self.player.reload(ignore_cache=True), 8)

    async def stop_player(self):
        if self.player is not None:
            self.operation = "Closing player"
            tab, self.player = self.player, None
            if tab in self.browser.tabs:
                with span(self.operation, 5):
                    await asyncio.wait_for(tab.close(), 5)


class Miner:
    def __init__(self, kick, log, status=None):
        self.kick, self.log = kick, log
        self.status = status or (lambda text: None)
        self.current = ""
        self.last_change = self.last_minutes = 0
        self.cooldown = {}
        self.claim_attempts = {}
        self.pending = set()
        self.offset = 0

    async def verify_player(self, slug):
        # Try a muted start immediately. Give the player time to attach its media source.
        for attempt in range(2):
            deadline = monotonic() + 12
            while True:
                if await self.kick.playing(slug):
                    return True
                left = deadline - monotonic()
                if left <= 0:
                    break
                self.status(f"{slug} • {self.kick.player_error} • attempt {attempt+1}/2 • {left:.0f}s left")
                await asyncio.sleep(2)
            self.log(f"{slug} • {self.kick.player_error}. " +
                     ("Reloading…" if attempt == 0 else "Trying another channel."))
            if attempt == 0:
                await self.kick.recover(slug)
        return False

    async def claim(self, campaign):
        if campaign.needs_link:
            raise KickError("Link your game account to Kick before claiming rewards.")
        for reward in campaign.rewards:
            key = (campaign.id, reward.id)
            if reward.claimed and key in self.pending:
                self.pending.remove(key)
                self.log(f"Kick confirmed the claim – {reward.name}")
        for reward in campaign.ready:
            key = (campaign.id, reward.id)
            if self.claim_attempts.get(key, 0) > monotonic():
                continue
            self.claim_attempts[key] = monotonic() + 300
            await self.kick.request("claim", {"campaign_id": campaign.id, "reward_id": reward.id})
            self.pending.add(key)
            self.log(f"Claim submitted – {reward.name}. Waiting for confirmation.")

    async def stop(self):
        self.current = ""
        await self.kick.stop_player()

    async def tick(self, campaign, preferred=""):
        debug.info("Campaign | channel=%s progress=%s/%s min unchanged=%.0fs",
                   self.current or "-", campaign.minutes, campaign.goal,
                   monotonic() - self.last_change if self.current else 0)
        if campaign.complete or campaign.ends <= datetime.now(timezone.utc):
            await self.stop()
            return "Watch time complete." if campaign.complete else "Campaign ended."
        if self.current:
            now = monotonic()
            if campaign.minutes != self.last_minutes:
                self.last_minutes, self.last_change = campaign.minutes, now
            live = await self.kick.live(self.current, campaign)
            if live and now - self.last_change < 480:
                if await self.verify_player(self.current):
                    return f"Playing • {self.current}"
            self.log(f"Switching channels. {self.current} went offline, changed games or stopped earning progress.")
            self.cooldown[self.current] = now + 240
            await self.stop()

        attempts = 0

        async def start(slug):
            nonlocal attempts
            if self.cooldown.get(slug, 0) > monotonic() or not await self.kick.live(slug, campaign):
                return False
            attempts += 1
            self.status(f"{campaign.game} • {slug} • Starting stream…")
            self.log(f"Checking playback • {slug}")
            await self.kick.play(slug)
            if not await self.verify_player(slug):
                self.cooldown[slug] = monotonic() + 90
                await self.kick.stop_player()
                return False
            self.current = slug
            self.last_change, self.last_minutes = monotonic(), campaign.minutes
            self.log(f"Playback started • {slug} • {campaign.game}")
            return True

        if preferred and campaign.accepts(preferred) and await start(preferred):
            return f"Playing • {preferred}"
        self.status(f"{campaign.game} • Finding live channels…")
        choices = [s for s in await self.kick.discover(campaign)
                   if s != preferred and campaign.accepts(s)]
        self.log(f"{campaign.game} • {len(choices)} potential channels")
        if choices:
            pos = self.offset % len(choices)
            for slug in (choices[pos:] + choices[:pos])[:10]:
                self.offset += 1
                if await start(slug):
                    return f"Playing • {slug}"
                if attempts >= 2:
                    break
                await asyncio.sleep(0.5)
        if attempts:
            return "Playback failed. Trying another channel on the next check."
        return "No eligible live streams found. Checking again shortly."
