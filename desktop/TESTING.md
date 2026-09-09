# Verification record, 2026-09-09

## Scope

Apple Silicon Mac, macOS 26.5.2. Native executable targets macOS 14+. Cross-platform
installability and older supported macOS versions have not been tested.
No new live helping upload was authorized or performed during app development.
The earlier five-hour test was ended at the user's request. Its last segment had
already exited on a read-side HTTP 503 after 39m45s; total new acknowledgements: 26,
excluding four historical baseline uploads. Acceptance and earnings are unverified.
The temporary test monitor was restored to the original daily 10:00 sign-in task.

## Reproducible checks

- `python -m unittest discover -s scripts -p 'test_*.py'`: 111 passing tests using
  the build environment, Python 3.12.14 / pypdf 6.10.0.
- Three added loopback HTTP integrations exercise the desktop controller's login,
  in-memory cookies, account identity, unchanged PDF checks, real MD5 upload
  handshake against a fixture, persistent ledger, restart and ambiguous-ack guard.
  The resolver is substituted. These are not real website uploads.
- App `--self-test` verifies embedded-engine connection, disabled unauthenticated
  controls, upload default off, localized error state and 300-row log cap. Native
  view snapshots cover login, compact window, running/error layout and dark mode.
  Running screenshots contain explicitly marked synthetic data, not live activity.
- `desktop/smoke_test.py APP --output PRIVATE_DIR` runs 10 packaged-engine
  start/protocol-validation/shutdown cycles and five native app scenes. PATH is
  restricted to system folders with no Python, Node, Codex or browser injection.
  Checks exact exit status and scans diagnostic logs for the test password marker.
- A bundled-engine real public download of 10.3389/fpsyg.2022.863313 returned `ready`:
  12 pages, matching DOI/title/first author, readable text, Crossref CC BY VOR license
  and matching file license annotation. Source: OpenAlex location / Frontiers PDF.
  No upload or Zotero import was performed. This is not page-by-page completeness QA.
- App deep ad-hoc codesign verification passes. Python, pypdf and bootloader license
  notices ship in Resources/Licenses. Excluding optional PIL reduced app size to ~23 MiB.

## Defects found and corrected

1. Read-side 503 terminated the old test. GET 502/503/504 now has one local retry;
   the desktop controller adds at most two bounded cycle backoffs. POST never retries.
2. Original quit implementation nested AppKit's termination loop from a main-queue
   callback, starving the completion callback; EOF handlers also kept firing.
   Exit now cancels the first close, waits asynchronously for the worker, then
   terminates. EOF handlers detach immediately. Retested with real app processes.
3. PyInstaller cannot spawn a child using the development source-script path.
   Frozen lookup uses the bundled executable's `resolve` mode; source mode retains
   the original entry point. Regression coverage checks both execution forms.
4. Per-day accounting alone could reset at UTC midnight. Desktop per-run lifetime
   attempt ceiling is also checked inside the candidate/upload loop.
5. Network recovery must not clear a user stop or reopen an uncertain upload.
   A separate stop-request latch and ledger circuit guard preserve both conditions.
6. Stop input uses bounded select/os.read, not a blocked buffered daemon reader.
7. New GUI protocol caps emitted title/DOI lengths and accepts bounded 256 KiB
   snapshots, including 100 multibyte titles. Logs follow last event ID even after
   the 300-row window stops growing. Reaching upload cap avoids an extra 30s sleep.

## Remaining acceptance gates

Actual private login through the installed app passed on 2026-09-09: the user
confirmed the ready state, and local HTTP diagnostics confirmed login and account
verification without Chrome (about 9.2 seconds end to end). Credentials and cookies
were not written to the diagnostic log. This does not verify live uploading.

Actual upload through the app in a new explicitly bounded live run,
long-duration stability, site permission for
intended unattended scale, and public distribution signing/notarization are pending.
No installer claim covers Windows/Intel Mac. VoiceOver/real keyboard walkthrough
and a second clean Mac are not yet tested. A working native build is not proof of
24-hour availability, universal account access, or earned points.

Raw tests, screenshots, cached PDF and build intermediates remain under `_work/`.
They are not published; no automatic cleanup of old tests or PDFs was performed.
