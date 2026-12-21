# Kick Drops Miner

An unofficial, Kick-only desktop app for Windows. Queue timed campaigns, follow each reward in minutes and percent, and optionally submit claims. A dedicated browser plays one muted live stream at a time.

> [!IMPORTANT]
> **Select Google Chrome before signing in.** Chrome is the default and the recommended browser for this version. If you see **Automatic** or **Edge**, switch to **Chrome** first.
>
> **Do not watch Kick anywhere else on the same account while the miner is running.** Close other live streams in browser tabs, mobile apps and on other devices. Click **Stop** before watching Kick yourself. Overlapping sessions can make progress difficult to verify.

> [!WARNING]
> Kick restricts automated access. Using this tool may violate the [Kick Terms of Service](https://kick.com/terms-of-service) or [Kick Drops Terms](https://kick.com/kick-drops-terms). You could lose rewards or account access. Check the rules and only use automation where permitted. Kick and the game publisher decide eligibility and credit. This project has no affiliation with either.

[Build the EXE](#build-the-exe) · [Sign in](#sign-in-and-link-a-game) · [Start a queue](#start-a-queue) · [Read progress](#read-progress) · [Troubleshooting](#troubleshooting) · [Debug log](#debug-log)

## Build the EXE

You need Windows, [Google Chrome](https://www.google.com/chrome/), an internet connection and a Kick account. The build was tested with 64-bit Python 3.12 on Windows 11. Python is only needed to build or run from source.

1. Install [Python 3.12 for Windows](https://www.python.org/downloads/release/python-31210/) using the **Windows installer (64-bit)**. Include **pip**, **Tcl/Tk** and the **Python launcher**. Enable **Add python.exe to PATH** if offered.
2. On GitHub, choose **Code → Download ZIP**. In File Explorer, right-click the ZIP, choose **Extract All** and open the extracted folder containing `Build-EXE.bat`. Choose a writable location.
3. Close any running copy of the app. Double-click **Build-EXE.bat**. The first run downloads dependencies from PyPI, creates a local `.venv`, runs the offline tests and packages the app with PyInstaller.
4. Wait for **Ready** and the output path. Open **dist** and double-click **KickDropsMiner.exe**. Keep Chrome installed. You can move the finished EXE to another folder on this PC.

The build runs a packaged self-test before replacing the output. It does not sign in, start a stream or claim a reward. On failure, read the last lines of `build.log` beside the batch file. A previous EXE may still be present.

## Sign in and link a game

![The initial window with Chrome selected, the Sign in button and the empty campaign list](docs/01-start.png)

1. Check that the top-right browser menu says **Chrome**. Click **Sign in**. A separate, visible Chrome window opens on Kick. Enter your credentials on Kick and complete any sign-in challenge there.
2. Leave that window open and return to the miner. Click **Refresh**. The sign-in window closes and the app loads your campaigns in the background. On future launches, try **Refresh** first.
3. If a campaign says **Link your game account**, click **Link account**. On the [campaigns page](https://kick.com/drops/all-campaigns), select the game, choose **Connect** and finish the publisher's steps. Make sure the game account is the one that should receive the items.
4. Click **Refresh** again. If a queue is already running, click **Stop** before changing browsers, signing in again or linking a game.

The app uses its own browser profile. Your regular Chrome session is separate. Switching between Chrome and Edge also changes profiles and may require another sign-in. **Automatic** normally tries Edge first.

## Start a queue

1. Select a campaign in the upper table. Hold **Ctrl** and click additional rows to queue more games. The app starts with the earliest local end time. Only one stream plays at a time.
2. Leave **First channel (optional)** empty for automatic selection. For a Rust campaign, the app looks for live Rust channels. If the campaign lists specific channels, the search stays within that list.
3. To try a particular channel first, enter a name such as `oilrats` or a full URL such as `https://kick.com/oilrats`. This is an example, not a guarantee of eligibility. The channel must be live in the right category. A restricted campaign must also allow it.
4. Leave **Auto-claim rewards** checked for automatic submission, or uncheck it to claim manually in your [Kick inventory](https://kick.com/drops/inventory).
5. Click **Start**. Look for **Checking playback**, then **Playback started** in the activity area. Keep the app open and Windows awake. Background video still uses bandwidth and system resources.

**Stop** clears the queue and stops playback while keeping the browser signed in. To change the queue, stop, select the new rows and start again. Closing the main window shuts down the dedicated browser. The queue is held in memory. Kick retains the progress it has credited.

## Read progress

![Example Rust campaign showing 38 percent overall, 76 percent for the next drop and two queued campaigns](docs/02-queue.png)

*The screenshots use the application with sample campaign data and example diagnostics. They do not show a live account.*

In this example, Kick has credited **92 minutes**. The same minutes count toward several thresholds.

| Where to look | Example | Meaning |
| --- | --- | --- |
| Overall progress | 38% · 92/240 min | The last reward requires 240 minutes. |
| Next drop and green bar | 76% · 92/120 min | The next reward needs 28 more minutes. |
| Reward status | Claimed | Kick reports that this reward has been claimed. |
| Reward status | Ready to claim | The threshold is met. Claim confirmation is still outstanding. |
| Queue | 1, 2 | Rust is first. The next campaign can run if no suitable Rust channel is available. |
| Last sync | 14:20:00 | The local time of the last successful update. |

Percentages round down. The app checks credited time about every two minutes. **Playing** means the video is moving. Check **Last sync** and the credited minutes to verify progress. The app may switch channels if a streamer goes offline, changes games or earns no new credit for roughly eight minutes.

With auto-claim enabled, **Claim submitted** means the request was sent. Wait for **Kick confirmed the claim** or verify the item in your inventory. If a reward stays ready, check the game link and the campaign deadline. Claim it manually if needed.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| The build stops at step 1 | Verify that Python 3.12 includes Tcl/Tk, pip and the launcher. If you moved an old `.venv`, extract a fresh source copy and build again. |
| Dependency download or EXE copy fails | Check internet access, close the running EXE and look at `build.log`. Use a writable folder outside the ZIP. |
| Edge shows `0xc0000142` or fails to start | Dismiss the error, select **Chrome** explicitly, then **Sign in** and **Refresh**. If Chrome also fails, check whether it starts normally outside the miner. |
| Sign-in prompt or HTTP 401 | Stop the queue. Sign in again with the same browser selected, then click **Refresh**. |
| Access denied or HTTP 403 | Check the account, game link and campaign rules on Kick. Stop if access is denied. |
| Too many requests or HTTP 429 | Wait at least five minutes. Repeated refreshes do not shorten the wait. |
| No timed campaigns | Check the active dates on Kick. The app filters out inactive and unsupported campaign types. |
| No eligible channels | Clear **First channel**, check restrictions and try again when an eligible streamer is live. A matching game alone does not guarantee credit. |
| Checking playback lasts a while | Each attempt allows about 12 seconds for video to start. The app can reload once before trying another candidate. |
| Video plays but minutes stay unchanged | Close other Kick streams on every device. Check the linked game account and inventory. Allow several syncs before comparing progress. |
| Repeated `TimeoutError` or `ProtocolException` | Open **Debug log**. Check which operation failed and whether the next attempt succeeded. If retries keep failing, stop, verify Chrome and your connection, then refresh and start again. |

For a timed-out or interrupted background read, the app can retry in a fresh inventory tab. A failed connection during a queue can trigger a browser restart after 5, 15, 30 and then 60 seconds between attempts. The queue survives these automatic retries. If the browser itself cannot start, the queue stops so you can change browsers. A claim request is never immediately replayed by the inventory-tab recovery step.

## Debug log

![Debug window with sample channel, playback and progress entries, Refresh and Copy controls](docs/03-debug.png)

Click **Debug log** above the campaign table. **Refresh** in this window reloads the latest 400 lines. **Copy** refreshes the view and copies those lines to the clipboard.

- Look for the first `ERROR` or `RESTART` near the time of the problem. Read the operation name, elapsed time, exception type and the next `OK` line.
- Compare `Player | state=playing` with `Campaign | … progress=…`. A moving player and an unchanged credit total are separate signals.
- For a bug report, include the app version, browser, Windows version, reproduction steps and a short, reviewed excerpt. Remove personal data, channel names and local paths. Never publish session cookies, tokens, browser profiles or an entire build folder.

### Local data and removal

Press **Win + R**, enter `%LOCALAPPDATA%\KickDropsMiner` and press **Enter**. The `Browser` folder holds separate local profiles. Treat them like a signed-in browser. The current `kick-debug.log` rotates at 2 MiB with up to three backups.

To sign out, stop the queue, open **Sign in** and use Kick's sign-out menu in that browser. To remove local data, close the app first. Only remove the dedicated `KickDropsMiner` data folder if you want to discard its saved sessions and diagnostics. **Other copies of this app under the same Windows account share this folder.**

## For developers

Run these commands from the extracted source directory in PowerShell. The first command builds the application without pausing for a keypress.

```powershell
.\Build-EXE.bat --no-pause
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe app.py
```

The EXE accepts `--self-test` for offline UI, driver import and logging checks. The optional `--browser-test` also opens a temporary browser on a local test page. Neither check verifies live Kick playback or reward credit. For the windowed EXE, use `Start-Process .\dist\KickDropsMiner.exe -ArgumentList '--self-test' -Wait -PassThru` and check for exit code 0.

| File | Purpose |
| --- | --- |
| `app.py` | English interface, queue controls, synchronization and reconnects |
| `miner.py` | Campaign data, browser control, playback checks and claims |
| `diagnostics.py` | Rotating logs and filtered exception details |
| `test_miner.py` and `test_diagnostics.py` | Offline tests |
| `Build-EXE.bat`, `requirements.txt` and `KickDropsMiner.spec` | Windows build |
| `docs/` | Guide screenshots |

Kick's website and endpoints can change. See [Third-party notices](THIRD_PARTY.md) for attribution and dependency information.
