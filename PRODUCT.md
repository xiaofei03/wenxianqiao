# AbleSci Helper

## Register

product

## Users

Chinese-speaking researchers who want to sign in, start a bounded literature-helping
run and inspect results without operating a terminal or sharing browser tabs.
Initial target: this user's Apple Silicon Mac. Other OS builds are not yet promised.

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

## Brand Personality

Clear, restrained, reliable. Confirmed by the user on 2026-09-09.

## Anti-references

No marketing dashboard, flashy animation, browser-tab dependency, mandatory terminal
setup or unexplained counters. Never conflate uploaded, accepted and earned points.

## Design Principles

- Contact email is required for GUI helping and DOI requests; API keys are optional.
- One account for both workbenches. Opt-in remembered session uses macOS Keychain,
  never plaintext password/cookie storage, and never restarts upload authority.
- Account balance and pending rewards are separate; unknown stays unknown, updates
  are bounded polling and estimated total is not guaranteed income.

- One visible primary task and a persistent stop control while work is active.
- Explain state, limits and recovery actions where the user needs them.
- No secret logging, silent upload authorization or automatic restart after ambiguity.
- Native Mac forms and keyboard affordances over decorative web components.

## Accessibility & Inclusion

User confirmed keyboard operation, clear contrast and reduced motion. Use native
semantic controls, text labels alongside status color, scalable layouts and no
decorative animation. Accessibility verification is scoped to tested states.
