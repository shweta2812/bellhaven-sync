"""
Pipeline: scrape -> fetch CRM -> classify -> write pending proposals.

Idempotency lives here. Every proposal has a deterministic `key`. A decisions
file (decisions.json) records which keys have already been approved or
rejected. On every run we drop any proposal whose key is already decided, so a
second run never re-proposes settled items. The classifier is also
self-guarding: once a change lands (parent fixed, duplicate_of set,
chow_current_account set, status flipped) the condition that produced the
proposal no longer fires.

Run:   python pipeline.py
Output: proposals.json  (the pending review queue the app reads)
"""

import json
import os
import sys

from scraper import scrape_locations
from crm_client import CRMClient
from matching import classify

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
PROPOSALS_FILE = os.path.join(DATA, "proposals.json")
DECISIONS_FILE = os.path.join(DATA, "decisions.json")


def load_decisions():
    if os.path.exists(DECISIONS_FILE):
        with open(DECISIONS_FILE) as f:
            return json.load(f)
    return {}


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)


def run():
    print("1/3  Scraping Bellhaven website ...")
    locations = scrape_locations()
    print(f"     {len(locations)} communities found on the site")

    print("2/3  Loading CRM accounts ...")
    client = CRMClient()
    accounts = client.list_accounts()
    print(f"     {len(accounts)} accounts in the CRM")

    print("3/3  Classifying ...")
    proposals = classify(locations, accounts)

    decisions = load_decisions()
    pending = [p for p in proposals if p["key"] not in decisions]

    save_json(PROPOSALS_FILE, pending)

    by_type = {}
    for p in pending:
        by_type[p["type"]] = by_type.get(p["type"], 0) + 1
    print(f"\n{len(pending)} pending proposals "
          f"({len(proposals) - len(pending)} already decided):")
    for t, n in sorted(by_type.items()):
        print(f"   {n:>3}  {t}")
    print(f"\nWrote {PROPOSALS_FILE}")
    print("Now run:  python review_app.py   and open http://127.0.0.1:5000")
    return pending


if __name__ == "__main__":
    try:
        run()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
