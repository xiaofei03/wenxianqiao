# 文献桥 0.2.2 / build27

## Scope

- Initial request waiting phase: target 3 seconds after the previous read completes.
  Default phase duration remains five minutes; later checks remain ten minutes.
  One website operation at a time, bounded server/network-error backoff unchanged.
- GUI / Python admission / MCP accept up to 30 unique DOI inputs. Paid batch
  balance >1000, per-item and whole-batch caps, deduplication and reservation guards
  remain in place. Two free retrieval workers, not 30 simultaneous transfers.
- **30 is an app queue limit, not AbleSci's native bulk-post limit.** Official
  native maximum remains unverified: public create page redirects to login;
  browser control timed out and the configured search provider had no credits.
  No native bulk POST endpoint was guessed or enabled. No paid test posts made.
- Request pane: bounded responsive form, persistent submit/budget summary,
  independently scrolling task list, optional request details and AI popover.
- Sidebar: drag width (240–400 logical px, narrowed as needed to preserve main
  content), upper-left toggle / Control-Command-S; navigation remains accessible
  while hidden. Width/visibility remembered. Helping logs start collapsed;
  drag upper edge or accessibility adjustment to resize, bounded to preserve records.

## Validation

- 311 Python unit tests; includes 30/31 boundary, MCP transport, five-minute
  metadata fallback, three-second scheduling, 429 backoff, two-worker bound.
- 19 Zotero-extension mocked assertions; no new live Zotero changes in this run.
- Packaged smoke: 10 actual engine launches with synthetic cached-PDF save/reuse;
  22 offscreen native UI scenes (minimum / wide / dark / advanced / sidebar /
  logs). These are fixture tests, not new live paid-request tests.
- UI inspection led to shortening the form and moving infrequent Zotero repair
  actions into a connection menu to avoid clipping at minimum window size.
- Pointer-drag interaction is implemented with global coordinates and bounded
  dimensions; live computer-control service was unavailable, so actual pointer
  gestures were not verified through that service. Rendered endpoints and clamp
  calculations were checked, not misrepresented as pointer automation.

## Delivery

Candidate package only; do not replace the installed/running 0.2.1 app this turn.
No credentials, account databases, user PDFs, or test logs included in the app.
Unchanged cleanup policy: verified delivered staging is cleaned by the engine;
recovery files retained for incomplete imports; bounded UI log/record counts.
