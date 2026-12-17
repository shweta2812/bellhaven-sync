# Bellhaven CRM Sync

Keeps the CRM's picture of which facilities belong to Bellhaven Senior Living in
step with Bellhaven's public website. It scrapes the live community list,
compares it to the CRM, and proposes changes a human approves in a local review
app. Approved changes write back through the CRM API.

## What it does

For every Bellhaven community on the website it decides one of:

- **confident match** – already linked correctly, no action
- **re-parent (direct)** – account sits under the wrong parent (or none) and can
  be moved directly
- **re-parent (CHOW)** – account has billing history **and** open AR, so per the
  billing SOP it is preserved and a *new* account is created under Bellhaven,
  linked by `chow_current_account`
- **name sync** – address matches but the CRM name is stale
- **create** – live community with no CRM account yet

Plus, across the CRM:

- **duplicate** – two accounts for the same address; the one with billing history
  survives, the other is set `Inactive` with `duplicate_of_account`
- **off-site review** – an account under Bellhaven that no longer appears on the
  website; flagged `Needs Review` for a human to confirm a divestiture/closure

Matching is **address-first** (street number + zip), because facility names drift
when ownership changes. Name similarity is only a fallback.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate   # or use your conda env
pip install -r requirements.txt
export CRM_TOKEN=bh_cxwcaSUftM69CJYv4H_n4w            # your sandbox token
```

## Run

```bash
python pipeline.py        # scrape + fetch + classify -> data/proposals.json
python review_app.py      # open http://127.0.0.1:5000 and approve/reject
```

Approving a proposal writes it to the CRM immediately. Every decision is saved in
`data/decisions.json`.

## Daily / safe re-runs

Re-run `python pipeline.py` any time. Decided proposals never reappear
(`decisions.json`), and once a change lands the condition that produced it no
longer fires (parent fixed, `chow_current_account` set, `duplicate_of_account`
set, status flipped). Schedule configs are in `schedule/` (a cron line and a
GitHub Actions workflow); neither needs to be live for this exercise.

## Verify without touching the CRM

```bash
python selftest.py        # offline: parser + classifier on captured samples
```

## Files

| file | role |
|------|------|
| `crm_client.py` | API wrapper (list / get / create / patch) |
| `scraper.py`    | website scraper |
| `matching.py`   | normalization + classification (the brain) |
| `pipeline.py`   | orchestration + idempotency |
| `review_app.py` | local approve/reject UI + write-back |
| `selftest.py`   | offline validation |
| `schedule/`     | cron + GitHub Actions |
