---
name: ablesci-helper
description: Scripted AbleSci literature helping—find redistributable OA PDFs, verify them and upload to other users' requests. Use for automated 应助 and helping-bot tests, not personal downloads or Zotero import.
---

# AbleSci helper

Independent Python program; no runtime dependency on scansci-pdf or Zotero.
Read [the operating reference](references/assist-bot.md) before live helping.

For the independent macOS GUI use [desktop/README.md](desktop/README.md).
The SwiftUI app embeds Python/pypdf and communicates with `desktop_worker.py` through
private pipes, not an AI service or browser tab. Never substitute Chrome-session
tests for the app's actual HTTP login tests. Ending an earlier test cancels its
upload authority; the app defaults to verification-only until the user enables uploads.

Use `scripts/assist_bot.py` with a private stable work directory and explicit upload
authorization/cap. Prefer existing `--browser-session` for local macOS self-tests;
it executes same-origin HTTP without clicks, focus changes or cookie export. Pure
HTTP mode supports Unix/cloud with secret injection. Do not install a service merely
because the user asks to test. CAPTCHA/login challenges stop. The desktop app
isolates ambiguous writes per paper and continues unrelated work; CLI stays strict.
Neither mode retries an ambiguous write or refunds its attempt. See desktop notes.
For long local tests, the explicit `prepare-browser` setup creates/reuses a separate
plain-text same-origin tab, preserving the active tab. Pass its returned URL with
`--browser-tab-url`; do not use a daily browsing tab as a persistent request worker.
Add `--worker-window` to preparation when the user wants isolation from daily tabs;
this creates/reuses a separate minimized Chrome window, not a separate profile.

Prioritize direct OA publisher PDF URLs and licensed Elsevier API PDFs before slower
discovery. Subscription access is not redistribution permission. Preserve effective
VOR license, file identity/readability and unchanged-byte checks. No self-help loops.
Thirty seconds is a performance target to measure, not a promise or reason to skip
validation. Record discovery-to-ack time, uploads and actual acceptance separately.

Existing config can be read explicitly with `SCANSCI_CONFIG=/private/config.json`;
otherwise configure this program's `~/.config/ablesci-helper/config.json` using
`scripts/free_sources.py --configure`. Never copy credentials to this skill or Git.

Run `python3 -m unittest discover -s scripts -p 'test_*.py'` for local tests.
Four live uploads and their account/file attribution were verified on 2026-09-09;
the reference records individual timings and cache distinctions. Acceptance/earnings,
cloud deployment and 5–24 h stability remain unverified. Passing tests is not earnings.
