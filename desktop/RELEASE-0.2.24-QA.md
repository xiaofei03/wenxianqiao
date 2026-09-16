# 0.2.24 / build 49 — release verification

2026-09-16, macOS Apple Silicon. Isolated build only; the installed 0.2.23 app,
its running processes, credentials, request ledger and Zotero library were not replaced.

## Changes

- Official arXiv landing-page identifiers accepted as DOI aliases only with matching
  canonical path, citation_arxiv_id and title. Opening PDF identifier plus title/author
  can yield verified; literal doi_match remains false when the DOI is absent.
- Conflicting first-page DOI/arXiv identifiers and explicitly mismatched versions
  remain blocked. Existing readability/page-count gates are unchanged.
- Request form errors identify the missing/ambiguous field before a write. Date
  input values and supported quoted JS assignments are accepted only if unambiguous
  and valid; no inferred submission targets or invented dates.
- Retry without an original post returns to free discovery. Existing PDFs/posts,
  uncertainty receipts and point reservations retain priority and authority.
- Display-only balance refresh: idle 60 seconds, busy 120 seconds. Pre-spend
  balance/limit checks are unchanged.
- Explicit title search uses Crossref, DataCite and OpenAlex; 3 concurrent provider
  requests with an 8-second discovery limit, shared quota coordination, bounded
  partial results, manual DOI addition, normalization/deduplication and 30-item cap.
  No automatic download/payment on selection. Successful complete searches can be
  reused for 5 minutes; maximum 32 in-memory queries.
- Impeccable product guidance applied to the existing native interface: bounded,
  collapsible search results inside the form, visible batch action and queue, no modal.

## Evidence

- Python: **561 tests passed**, 18.076 seconds; log at
  `_work/title-0224/regression-final.log` (isolated caches per test).
- Final unchanged signed build: **10 packaged-engine runs and 33 UI scenes passed**;
  cached fixture end-to-end median **0.587 seconds**. UI checks include title-result
  delivery/routing, stale replies, deduplication, append-only selection and batch cap.
- Windows installer contracts: **10 tests passed**. No Windows executable built or
  Windows GUI validation claimed for this macOS release.
- arXiv 2608.29843: official landing page resolved in 3.69 seconds; actual PDF
  transfer 1.95 seconds, **843,501 bytes / 38 pages**, validated as verified via
  `opening_arxiv_id`, matching title and first author. SHA-256:
  `c4346f8d8e1d07dc9868e945fdde6086eaf9fd4605fc68a9c0d7e8eb785cd9bc`.
- Two public title-query samples: **3.88 / 2.46 seconds**, intended DOI ranked first
  in each. Different DOI records are not merged merely because titles match.
- Packaged-engine title query: **3.871 seconds**; concurrent configuration reply
  **0.001 seconds**; repeated query served from cache; shutdown during a fresh
  search **0.104 seconds**, no remaining title-search child.
- Raw sanitized observations: `_work/title-0224/live.json` and
  `_work/title-0224/frozen-title-report.json`.
- UI fixture screenshots use synthetic accounts/collections, not the real library.
  Actual new-panel dark appearance was separately checked in
  `_work/title-0224/dark-confirmation/ui.png` (122 assertions passed).

## Limits

These small live samples demonstrate the repaired path, not a guarantee of all
papers or sustained hourly throughput. No live AbleSci post, upload, acceptance,
paid download or Zotero mutation was performed. No captcha/access-control bypass.
Final package/CRC/signature/private-configuration scan is recorded separately in
`_work/title-0224/package-report.json`; final unchanged-binary UI/engine smoke
results are in `_work/title-0224/smoke-release/report.json`.
