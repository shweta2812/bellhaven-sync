# Writeup

**Matching approach.** I treat the website as the source of truth for which
facilities currently belong to Bellhaven, and match each live community to a CRM
account on **address, not name** — facility names drift when ownership changes
(the CRM's "Bellhaven Rehab and Nursing of Grove City" is the site's "Bellhaven
Rehabilitation & Nursing of Grove City"), but the street number and zip stay
put. The join key is `street_number + zip`, with normalized street text and a
name-similarity fallback for edge cases like a PO-box billing address. From the
match I classify each location: confident match (no action), wrong or missing
parent (re-parent), stale name (name sync), or no account at all (create). Across
the CRM I separately detect duplicates (same address → keep the copy with billing
history, mark the other `Inactive` with `duplicate_of_account`) and accounts
still under Bellhaven that have dropped off the website (flag `Needs Review`).

**The CHOW rule** is handled before any re-parent: if an account has lifetime
revenue **and** open AR, I never move it. I create a new account under the
correct parent and set `chow_current_account` on the old one, preserving it for
billing. If there is no revenue or no open AR, I re-parent in place. Nothing
writes without a human approving it in the review app, and every decision is
logged so daily re-runs are idempotent.

**How I used AI tools.** I used Claude as a build partner. I had it inspect the
API spec and a few sample pages, then design the classifier and the CHOW
handling, and I checked its work against the real data — I validated the matcher
on the actual CRM accounts with an offline self-test before running anything
live, confirming each planted case (two CHOW facilities, a direct re-parent, an
orphan, a duplicate, a missing location) classified correctly. I directed the
structure, reviewed every write path, and ran the live approvals myself.

**What I'd build next.** Confidence scoring surfaced in the UI so low-certainty
matches sort to the top; syncing contacts via the `/contacts` endpoints, not just
accounts; a diff view that shows before/after for each account; and a small test
suite around the normalization rules so new address formats don't silently break
matching.
