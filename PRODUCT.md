# AbleSci Helper

## Confirmed dual-platform direction (2026-10-02)

For the 0.4.0 synchronization candidate, the shared product contract supersedes
the historical Windows-only design choices below. The user selected the Mac
interaction model: provider configuration opens a modal without replacing the
workbench; personal literature tasks and title results use cards, with actions
bound to each task, and a segmented local/Zotero destination selector.
Warm colors, auto-checkin enabled, batch budget 200 and per-paper cap 120 are
shared defaults; upgrades preserve saved choices. An upload authorization is
still not a saved default. The new layout does not change retrieval or quotas.

This iteration explicitly defers long-running acceptance and native Zotero
tests at the user's request. They remain untested, not waived passes. Modal/card
regressions and bounded offline native build/install checks continue. No main
merge, Release or replacement of the user's installed app is authorized.

## Register

product

## Users

Chinese-speaking researchers who want to sign in, start a bounded literature-helping
run and inspect results without operating a terminal or sharing browser tabs.
Initial target: this user's Apple Silicon Mac. A separate Windows 11 x64 Qt preview
is implemented under desktop/windows, using the same engine. Windows-native build,
DPAPI/ACL and live-site/Zotero acceptance are required before a stable Windows release.
Do not replace or stop the installed Mac version when preparing Windows artifacts.

## Product Purpose

An independently executable desktop app around the helping engine, with optional
personal Zotero import and no AI dependency. User controls credentials, upload authority, duration
and count. Accurate state and safe stopping matter more than promising earnings.
The DOI-download workbench saves verified PDFs to a user-chosen local
directory OR imports into a selected personal Zotero collection, without an AbleSci login or any upload. Its worker and records are
isolated from helping; both surfaces share in-memory provider configuration.
Both workbenches occupy the same main window with a persistent non-scrolling
sidebar. Navigation changes only the right pane, preserving engine and form state.
Distribute surplus sidebar height between groups and navigation controls rather
than accumulating a large bottom gap; keep all controls reachable at minimum size.
The request workbench optionally escalates missing PDFs to an explicitly budgeted
AbleSci request using the main engine's authenticated session. Paid requesting and
helping are serialized; free-only downloads retain their independent worker.
Expose polling, retained original requests, point reservations and stop controls.
Never label a local fixture test as verified live paid-request completion.

Version 0.2.2 accepts up to thirty DOI inputs (an app queue limit, NOT a verified
AbleSci native batch-post limit), two free lookup
slots, serialized website steps at helping safe checkpoints, metadata-first Zotero
fallback after five minutes, ten-minute late-file checks and restart reconciliation.
During the initial wait, target three seconds between completed checks; slow site
requests remain serial and rate-limit/network failures retain backoff. No catch-up bursts.
The personal workbench keeps submit/budget summary and task list outside the bounded
form scroller, with optional settings and an inline top-right AI switch. Sidebar can be resized/collapsed;
helping logs start collapsed and their upper edge resizes the panel when expanded.
Paid batch admission and every new post require balance >1000 plus per-item/batch
budgets. Default is free lookup with AbleSci fallback enabled, not paid-first lookup.
A separately installed, loopback-authenticated Zotero extension provides stable
existing-item attachment writes; the app never writes Zotero's database directly.
An opt-in local stdio MCP adapter exposes narrow tools to the running app. Only the
GUI can enable the connection. It shares current request-workbench settings and per-paper/
per-batch caps, without a second AI currency or allowance. Model arguments may only lower
those limits. Minimum-site-reward adaptation defaults on but never exceeds caps; one
disclosure contains both download results and logs. No public listener is opened.

## Brand Personality

Clear, restrained, reliable. Confirmed by the user on 2026-09-09.

## Anti-references

No marketing dashboard, flashy animation, browser-tab dependency, mandatory terminal
setup or unexplained counters. Never conflate uploaded, accepted and earned points.

## Design Principles

- Windows 0.3.4 shows confirmed local account upload totals separately from this
  run's submission attempts. Neither is acceptance or earned points. Use engine
  ledger counts, never the limited visible rows or incrementing UI events; unknown
  counts stay unknown. Sign-out/account transitions clear presentation statistics.
- Windows sidebar has no scrolling container. Compact two-column duration/cap and
  start/stop rows keep authorization, navigation and diagnostics fully visible at
  860×620 logical pixels; verify all control rectangles at native Windows scaling.
- Operational states and normal logs use concise Chinese, preserving original
  paper titles/DOIs. Unknown codes say a review is needed, never imply success.
  Bounded optional technical details retain diagnostic codes without new writes,
  network calls, authorization changes or lowered PDF/license checks.
- The sidebar footer displays the running bundle version and build number. It is
  selectable native caption text, not a network update check or a "latest" badge.
- The observed unrelated journal page can be reread twice within the same GET
  operation, at 3-second intervals, without repeating lookup or POST. Authentication,
  rate limits, unknown structures and identity conflicts remain strict; do not
  present bounded client recovery as fixing the remote website.

- Since 0.2.9, loopback MCP defaults on; a user's off preference persists. Login
  restores the preferred connection with current shared budgets, never starts helping.
  External clients still require configuration and an explicit destination collection.
- Sidebar toggle lives at the trailing edge of the sidebar brand row. When hidden,
  a compact top navigation row exposes restore, both workbenches and provider
  configuration directly, without an overflow menu. Helping state, elapsed time
  and wrapped, readable notices share the upper-right header area.
- New requests start at 10 points, with a 120-point per-paper maximum including
  fast-download reservations. Only explicit site minimum prompts can raise rewards;
  legacy lower caps and the independent batch total remain unchanged.
  Missing-PDF is an overlapping filter, including closed requests without attachments.
- Bibliographic repair uses one background metadata lookup, then fill-only updates
  to the original item/collection with extension capability checking. It never
  overwrites populated user fields, reimports PDFs or changes request budgets.

- Task filters use full account-scoped history and counts, with 100-row pages.
  Pending acceptance is not completed; a verified import remains intact if website
  confirmation needs review or the user stops tracking. Filtering never changes
  background polling, acceptance authority, budgets or task state.

- Contact email is required for GUI helping and DOI requests; API keys are optional.
- One account for both workbenches. Opt-in remembered credentials use device-local
  AES-GCM files and a local key (0700/0600); no Keychain dependency. This does not
  defend against same-user programs or copied directories; never restarts upload authority.
- Account balance and pending rewards are separate; unknown stays unknown, updates
  are bounded polling and estimated total is not guaranteed income.

- One visible primary task and a persistent stop control while work is active.
- Explain state, limits and recovery actions where the user needs them.
- No secret logging, silent upload authorization or automatic restart after ambiguity.
- Native Mac forms and keyboard affordances over decorative web components.
- Status filtering uses an account-scoped in-memory presentation snapshot, outside
  the website queue. It never starts downloads, reads SQLite on the input thread,
  or mutates tasks. UI pipe writes are ordered on a background queue.
- Shutdown cancels OA/metadata reads immediately, then waits for serialized write
  receipts and journals. Never force-kill a paid operation merely to close faster.
- No fixed publisher tiers or publisher leaderboard logs. Sample-shrunk retrieval
  history contributes at most ±5 score points; direct PDFs, age and exploration
  keep priority. Uncertain upload records are never deleted to free the queue.
  Automatic readback starts after discovery, skips confirmed uploads, and persists
  a 5-minute cooldown (30 minutes after repeated unresolved attempts). This is
  separate from the personal-request retry clock. Manual readback remains available.

## Accessibility & Inclusion

For Windows 0.3.2 the user explicitly requested more color and light motion (2026-10-01).
On 2026-10-01 the user replaced violet with a warm, technical direction for Windows:
graphite navigation, warm-white workspace and amber primary actions. Use one OKLCH
token palette (converted to sRGB for Qt), labeled semantic status chips and selected
navigation. Keep the Windows geometric book icon consistent without changing Mac assets.
Allow 180ms heading transitions only, honor Windows animation settings and a saved
reduce-motion checkbox. Do not animate task/log rows or delay operational controls.
This refines the older no-animation preference for Windows only; Mac is unchanged.

User confirmed keyboard operation, clear contrast and reduced motion. Use native
semantic controls, text labels alongside status color, scalable layouts and no
decorative animation. Accessibility verification is scoped to tested states.
