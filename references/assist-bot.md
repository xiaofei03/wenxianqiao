# AbleSci helper: operation and evidence

## Boundary and independence

This is an independent Unix Python 3.10+ program. It has no scansci-pdf import/path
dependency, Zotero code, personal-library writes, paid requests or GUI clicking.
Metadata, acquisition and PDF-validation code was separated from the user's
scansci-pdf revision f37a07e on 2026-09-09; subsequent helping changes stay here.
Installing this skill does not start a service.

Read-only lookup uses Crossref, public publisher links, entitled Elsevier API,
Unpaywall/OpenAlex and official PMC cloud. A download entitlement alone never
authorizes uploading to other people. Require effective Crossref VOR CC BY/BY-SA/CC0,
matching file license and exact DOI/title/first-author/readability checks.
PDF URI annotations count as exact DOI/license evidence; no links are executed.
For Elsevier's observed copyright footer, an explicit matching CC_BY_4.0 identifier
also counts. Preserve file bytes and author/copyright/license notices.

Skip subscription-only/unknown rights, special requests/supplements, own requests
and closed/already-uploaded requests. No multi-account points loops, CAPTCHA solving,
proxy rotation, cookie export, paid relay requests or access-control bypass.
Site copyright rules: https://www.ablesci.com/post/detail?id=07ya7J .
Permission for high-volume unattended operation is not established by working code.

## Local self-test (no password prompts or clicks)

Use a stable private work directory outside this repository. The existing macOS
Chrome adapter executes bounded same-origin HTTP via Apple Events in an already
authenticated AbleSci tab. It never focuses/navigates/clicks, exports cookies or
changes permissions. The tab must remain open, and existing JavaScript Apple Events
permission is required. Account verification must match the public profile ID.

For a local long-duration test, first run `prepare-browser --work-dir /private/assist-job`.
This explicit setup creates or reuses one background tab at
`https://www.ablesci.com/robots.txt#ablesci-helper-worker`, retaining the previous
active tab. It verifies a plain-text document with no scripts; HTML challenges,
redirects and ambiguous tabs fail closed. Existing browsing tabs are not navigated
or closed, and cookies remain in Chrome. The normal request adapter still never
opens/navigates tabs. Pass the returned exact URL as `--browser-tab-url` on run;
subsequent calls stop if that tab navigates elsewhere. Do not interact with the
worker tab while running. This isolates ordinary browsing, but does not prove
immunity to Chrome shutdown, discard, authentication changes or other failures.

If the user wants to keep daily browser tabs separate, use
`prepare-browser --worker-window --work-dir /private/assist-job`. This uses the distinct
`#ablesci-helper-worker-window` URL in a separate minimized normal Chrome window,
then the same explicit-URL request adapter. It neither moves nor closes existing
tabs. The login profile and Chrome application are still shared; quitting Chrome
or closing that worker window stops the job. This is not a browser-free deployment.

```sh
python3 scripts/assist_bot.py run --work-dir /private/assist-job \
  --own-user-id YOUR_PUBLIC_USER_ID --browser-session --allow-upload \
  --hours 0.17 --max-daily-uploads 5 --max-items-per-cycle 12 \
  --lookup-workers 2 --lookup-seconds 25 --publisher frontiersin --publisher plos
```

The upload cap must be explicitly authorized. These example values are not a
standing authorization for future unattended uploads. --max-daily-uploads counts
attempted writes per UTC day across resumes, including uncertain ones.
--browser-tab-url optionally pins one exact existing tab URL.

Existing private acquisition config can be read explicitly with SCANSCI_CONFIG.
Otherwise free_sources.py --configure writes ~/.config/ablesci-helper/config.json
with restricted permissions. Environment key fields are OPENALEX_API_KEY,
ELSEVIER_API_KEY, ELSEVIER_INSTTOKEN and SCANSCI_EMAIL. Never copy secrets to Git.

Pure HTTP/cloud mode uses in-memory login with ABLESCI_USERNAME/ABLESCI_PASSWORD
injected by a secret manager; the password is removed before child processes run.
--prompt-login is available for a user's private terminal, not agent-operated tests.
Cloud mode needs no browser or desktop. Login-only checks end their in-memory
session when they exit; they do not authenticate a subsequent process.

`scripts/test_headless_flow.py` exercises the actual CLI controller, HTTP login,
in-memory cookie handling, account checks, PDF revalidation, MD5 upload acknowledgement,
ledger and reconciliation against a loopback fixture. It verifies no repost after
restart (including uncertain acknowledgement), challenge-stop and secret-free logs.
The external resolver is substituted; socket transport is test-only loopback, not a
real cloud/TLS test. Live server login and long-running operation still need testing
on the selected host with private credentials and an authorized upload limit.

## Fast-path scheduling and diagnostics

- Default lookup ceiling 25 s; public metadata sockets capped at 8 s. The 30 s
  user target is measured, not guaranteed. Default polling 30 s; site calls remain
  at least 3 s apart. These are local limits, not claimed site quotas.
- Prioritize OA publisher hints, then Elsevier. Hints never authorize uploads.
  --publisher reads only exact currently advertised waiting-list filter links;
  it does not guess URLs. At most three filters, followed by normal-list fallback.
- Two concurrent read/resolve workers; slow work does not block a ready result.
  One thread owns SQLite, site checks and uploads. Same-DOI workers do not race.
  A large active upload can still delay another ready paper.
- Try explicit publisher PDF/Elsevier API before discovery. Unpaywall/OpenAlex
  fallback is parallel and bounded. No serial wait on discovery before known links.
- --lookup-seconds can be raised for slow networks. Original larger PMC downloads
  use two 512 KiB workers, ETag/Content-Range/per-part SHA-256 and final official MD5.
  Partial downloads checkpoint; no incomplete file can be uploaded.
- --retry-lookups rechecks old read-only lookup failures once per invocation.
  --retry-file-license revalidates old file-license parse failures once, after a
  parser fix. Neither resets an uploaded/uncertain state or the daily cap.
- runtime.jsonl stores safe phase/timing/status records, no passwords/CSRF/tickets.
  Read timeouts or an exact lost browser page slot retry once; POSTs never auto-retry.
  Malformed responses, navigation away from a pinned URL, challenges and permissions
  do not trigger this retry. PDF work runs in bounded child
  processes which terminate/reap on deadline or stop.
  Apple Events failures retain only a numeric system-error trailer, never the
  raw stderr which may echo secrets. The original failure phase survives draining
  other lookup workers. A healthy later probe cannot establish a past failure's cause.
- status reads the ledger. reconcile reads existing upload observations without
  reposting. No process lock deletion or new-ledger trick to evade uncertain writes.
- SIGINT/SIGTERM during read-side work exits cleanly (0), drains lookup children
  and checkpoints unfinished work for resume. Interruption after an upload has
  been reserved remains posting_uncertain and exits 2 for review, never reposting.
  Schema/authentication errors remain failures even if a stop signal also arrived.
  These cases have local regression coverage, including a real SIGTERM subprocess.

## Upload and verification contract

Recheck current request DOI/title/status/owner immediately before upload and verify
unchanged PDF bytes. Record posting_uncertain before /assist/upload-request:
its code 10 can complete a server-side MD5 fast upload. Code 0 provides a signed
storage ticket; a separate no-cookie/no-redirect HTTPS connection sends the file.
Code 2, challenges, changed ticket schemas and ambiguous acknowledgements stop.
This is the CLI default. Desktop 0.1.2 instead quarantines individual ambiguous
acknowledgements as `upload_quarantined`, retaining the original attempt/evidence,
and continues other eligible papers within the current authorized duration/cap.
Periodic read-only reconciliation may confirm them; they never re-enter the queue.
Auth/challenges/schema failures and repeated service-wide read failures still stop.
The real storage hostname observed on 2026-09-09 is ables1.oss-cn-shanghai.aliyuncs.com;
--upload-host can pin this exact hostname. Do not send site credentials to storage.
PMC upload filenames acknowledge NIH/NLM/PMC without changing the paper.

uploaded means server acknowledgement, not acceptance/earnings. Reconciliation
requires the exact filename and our public account in the same timeline event to
confirm upload attribution. A closed request alone does not prove acceptance.
Pending review and actual earned points must not be reported as successful payment.

## Live evidence: 2026-09-09

Four genuine uploads completed and their account/filename/DOI matches were confirmed
on the request pages. One was MD5 fast upload of a previously downloaded file;
three used actual storage transfers. At the verification time all four were pending
review, with no per-file points credited/verified.

| Request | DOI | Pages | Detail-to-ack s | Queue-inclusive s | Transfer |
| --- | --- | ---: | ---: | ---: | --- |
| jEBAry | 10.3389/fpsyg.2022.863313 | 12 | 15.029 | 15.029 | Cached PDF / MD5 fast upload |
| x6OWnV | 10.1016/j.eti.2025.104727 | 15 | 26.386 | 32.358 | Elsevier API / storage |
| Dk8DE8 | 10.3389/fendo.2025.1653328 | 12 | 25.339 | 31.313 | Unpaywall / storage |
| Dk8DAw | 10.3389/fcell.2020.593613 | 11 | 38.251 | 41.209 | Unpaywall / storage |

Queue-inclusive timing starts when a cycle's candidates are handed to the resolver;
it excludes login and list retrieval. These are successful-item timings, not the
entire debugging session or a representative population success rate. Many other
requests were skipped, closed, unlicensed, timed out or lacked verified PDFs.
The whole supervised test included fixes and restarts; do not present it as four
cold-start uploads finished in one minute.

Long-duration 5–24 h stability, cloud-network behavior and per-file earnings are not
yet proven. No daemon/scheduler was installed. Before deployment confirm site
acceptance of the intended scale, persistent private storage, non-root execution,
secret injection and public-only network egress. An exit-2 authentication/uncertain
write must not be blindly restarted by a supervisor.

A later authorized five-hour run on the same day stopped after 358.219 seconds
with browser_automation_unavailable, after seven additional actual storage-upload
acknowledgements (median detail-to-ack 23.455 s). It did not complete the five-hour
test. A subsequent harmless local JavaScript probe succeeded, but the old log lacks
the underlying error code: cause remains unconfirmed. Error-code/phase preservation
was fixed afterwards; this is a diagnostics improvement, not proof of stability.

Two subsequent segments in the original authorization window ran 52m36s and 6m;
the total reached 21 new acknowledged uploads (excluding the initial four), but
both segments stopped on lost browser request state. The last failure coincided
with new-document navigation in the shared tab; the navigation trigger is unknown.
A dedicated plain-document worker setup was added to isolate ordinary browsing.
Its existence and passing regressions are not a claim of 5-hour stability or earnings.

## Inspiration

- LucasLin21/ablesci-assist-guard (MIT): filtering and request-state rechecks.
- hai178912522/ablesci-cli (MIT): CLI/login organization, not its plaintext cookies.
- Shawp1n/literature-helper (MIT): resumable queue concepts.

These are design references, not copied third-party source or proof of bot permission.
