# Verification record, 2026-09-09

## 0.2.6 candidate, 2026-09-11 (not installed)

Live read-only sampling of 0.2.5 PID98400 showed ~100% CPU, 6.3GB physical
footprint and repeated main-thread SwiftUI graph/layout/SelectionOverlay work.
The independent engine remained responsive: the paid literature batch continued
to import files while the foreground app was unresponsive. This is not evidence
that a three-second network timer itself freezes the UI.

Changed the bounded personal task list from lazy, index-identified SwiftUI rows
to eager rows with stable task IDs and a native selectable single-line DOI field.
Native text values update only when changed; text selection/copy is retained.
Added a no-login, no-foreground 30-row update/reorder/resize stress test in
`desktop/ui_performance.py`. The old UI ALSO passes this synthetic scenario;
therefore this is a targeted mitigation, not proof of the exact live hang's cure.
Candidate stress: 8.89s end-to-end including boot/shutdown, peak RSS 166.91MiB,
30 main-loop update checkpoints pass. RSS is NOT comparable to the live sample's
physical-footprint counter. Need post-install observation with the real queue.

Requester now distinguishes explicit closure from answered and unrecognized
states. Missing links after answering do not end tracking. Unknown states retain
the original request and back off 15/30/60s; HTTP errors retain existing backoff.
Only explicit closure is terminal. On startup, old ambiguous closed records are
reconciled against their original IDs without reposting or resetting budgets.
New verified closures remain terminal across restart. Queue exposes site badge
and status without HTML, cookies or download tokens.

Final candidate: `_work/desktop-build/20260911-210208/文献桥.app`.
320 Python tests pass; packaged engine 10 cycles, 23 native UI scenes, five
durable queue/restart/MCP checks pass. No live site writes in these tests.
ZIP 13,215,541 bytes, signature and zip integrity pass; no account databases,
logs, credentials or PDFs packaged. SHA256:
`02848de791d58308769c8ef9304d0773718cb2cfdbe64c04db76ecf1d736ffc7`.
Current app not stopped or replaced: user requested waiting for this batch to
finish. Safe-idle upgrade permission requested because two old closed tasks
cannot re-enter tracking without the fix. Live closure reasons still unverified.

## 0.2.7 recovery and exact-file acceptance (2026-09-12, staged only)

Verified login wakes existing same-account polling tasks and clears stale auth
errors without re-posting, resetting reservations, or changing Zotero keys.
Retryable failures back off 60/120/240/300 seconds, capped at five minutes.
Healthy post-deadline waiting remains ten minutes; startup resumes pending jobs.

After successful Zotero delivery, re-read exact managed attachment, hash and
collection before acceptance. Match the recorded download file ID to its exact
timeline control. POST only type=accept to the observed /assist/file-handle
contract; no ignore_alert, reject, arbitrary note or guessed target. Persist a
confirming receipt BEFORE writing. Lost replies only cause GET reconciliation,
never another POST. Confirm the exact file's accepted badge AND completed request.
Legacy app-owned completed receipts may be checked; no whole-account batch accept.
Confirmation has independent bounded retry and preserves the completed PDF state.
Successful confirmation releases only already-authorized requests blocked by the
pending-acceptance gate. Unknown submission receipts stay in review.

Final build: `_work/desktop-build/20260912-095018/文献桥.app`, 0.2.7/build32.
341 tests passed, including one gate-release regression added after packaging
(test-only, no runtime change). Packaged engine ten cycles,
24 offscreen native UI scenes including acceptance states, and five durable queue/
restart/cleanup/MCP checks passed. Acceptance UI image visually reviewed.
Public website handler read-only inspection confirmed endpoint/fields; no real
acceptance POST, live Zotero write, credential replay or app replacement occurred.
Actual authenticated acceptance remains to be verified after authorized install.
Running installed app remained PID13138 with its original engine PIDs.
ZIP 13,227,934 bytes, signature and archive integrity passed, no PDFs/databases/
logs/credentials packaged. SHA256:
`fe97f250a0452148fb09e2ddf1aa2b2fda2e23ad1a02426407e4a50f2c1e7627`.

## 0.1.8 request workbench (2026-09-10, staged only)

Implemented in-app personal request fallback independently of scansci-pdf. Reuses
main engine session on its single worker thread; free-only downloads remain in the
separate personal worker. No app install, restart, live post or paid download made.

Read-only site inspection confirmed the create form and precheck, own-request list,
existing request detail, transfer config, token POST fields, channel/transport and
host validation rules. Inspection used an existing Chrome tab without navigating or
clicking it; this is development evidence, NOT app-native HTTP end-to-end evidence.
Runtime contains no browser use. No CSRF/cookie/signed URL saved in application state.

- 183 unit tests passed, including 23 new requester tests: simulated post/poll/PDF
  validation/save, free success without posts, history reuse, uncertain post across
  restart, wait expiry/resume, price/cap guards, wrong owner/DOI, invalid directory,
  expired login, history loop, token uncertainty, URL allowlist, credential-free
  node transport, truncated file rejection and private temporary-directory cleanup.
- Final packaged build: `_work/desktop-build/20260910-103001/AbleSci Helper.app`.
- Ten packaged engine protocol cycles and nine SwiftUI scenes passed, including
  request waiting, budget input validation, checked default-off request toggle and
  preserved auto-checkin default-on. Request screenshot visually inspected.
- Smoke output: `_work/request-smoke-20260910/report.json`; all UI records are
  synthetic. Local protocol timing is not a real literature-acquisition speed.
- Still unverified: app-authenticated live creation/precheck business outcomes,
  actual paid/free-highspeed receipts, actual token/CDN download and delayed human
  response lifecycle. Auth/CAPTCHA/schema, ambiguous writes and multi-file cases
  stop for review, never bypass or assume success.

No automatic acceptance: downloading to a personal destination does not authorize
accepting other old requests. Waiting defaults to five minutes and can be extended
by the user; timeout does not cancel the website request. Manual resume reuses it.

## 0.1.7 automatic check-in (2026-09-10, staged only)

Read the existing project daily-checkin script, then inspected only the existing
homepage's sign-in panel/script in Chrome. Observed `.btn-sign`, GET `/user/sign`,
and code=0 with data.signpoint/signcount. No actual sign-in was submitted in this
development run. Runtime uses the app's own HTTP login, never Chrome.

160 local tests pass, including 11 new scheduler/state tests. They cover Beijing
08:00, immediate login before 08:00, next day, wake after deadline, already done,
disabled/logout, absent panel, uncertain response persisted before mutation,
no replay after restart, corrupt state and malformed response. Tests use fixtures,
not actual overnight running or a live authenticated sign-in success claim.
Eight native UI scenes and ten packaged-engine cycles passed before a final
login-switch race correction; final package is rebuilt and signature checked.
Impeccable informed the native checkbox and concise inline state, with compact
layout visually inspected. Existing installed process remains unchanged.

## 0.1.4 personal DOI download (not installed over the running app)

147 local tests pass (4.460s). Fourteen new tests cover a license-less personal
download, Chinese directory names, repeated identical files, differing existing
files, symlinks, atomic exclusive rename, invalid DOI/path before network access,
cancel before/after lookup, wrong identity/error-page rejection, no login/ledger,
no sharing gate, bounded child cancellation/timeout/reaping and save-failure states.

Packaged smoke tests passed: ten engine protocol/start/stop cycles each also
resolved a synthetic cached DOI in a real child process, validated the PDF, saved
it into a selected directory and reused identical files on subsequent attempts.
This is a local cached-fixture end-to-end check, NOT a new online download test.
No AbleSci session or assist.sqlite was created by these downloads. No uploads.
Eight native UI scenes pass, each with 27 checks including isolated personal
engine startup, download without login and personal control availability while
the helping model is running. Both personal input/result screenshots were viewed.

The current 0.1.2 app/engine PIDs 52650/52665 remain running; the new build is
delivered as a separate ZIP, not installed. Shared in-memory provider settings
cannot be changed while either worker is busy. Closing the personal window stops
only its download; quitting the app gracefully ends both workers.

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

### 0.1.1 upload-race recovery (2026-09-09)

The user's subsequent 15-minute/30-attempt run paused after about 2m57s: one
acknowledged upload (yOlDRy, 19.805 seconds) and one uncertain storage callback
(eP6xep). The old logger did not retain the callback code/body, so the exact rejection
cause cannot be reconstructed. A later GET showed another user's bot upload plus
the site's explicit prohibition of additional uploads. An upload race is consistent
with this evidence, not a proven reconstruction of the missing callback.

116 tests pass, including no-POST readback promotion only on matching DOI/account/file,
competing-upload quarantine only with an explicit upload lock, unresolved/open/wrong
identity cases remaining blocked, persistent attempt counting and no reupload after
restart. Storage errors now retain only numeric HTTP/business codes and safe error
types, never arbitrary response bodies. Native UI includes a separate read-only check
button. Packaged engine: 10 clean-environment cycles pass, median 0.281s; all six UI
scenes pass, including the recovery scene (synthetic data, no real login/upload).

After gracefully closing the old app, acquired the actual account ledger lock,
made a SQLite backup, and used one fresh GET to reconcile eP6xep. Matching DOI plus
another uploader and explicit upload lock yielded `superseded_unconfirmed`, not
`uploaded` or failed. Its original unknown outcome and charged attempt remain.
No new real upload or retransmission was performed during this repair. Installed
0.1.1 and created the versioned ZIP; deep strict ad-hoc signature verification passes.
The old app and ledger backup are retained privately under `_work/`.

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
