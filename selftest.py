"""
Offline self-test. No network. Validates:
  A. the scraper parser against the real sample HTML we captured
  B. the classifier against the real Bellhaven CRM accounts, using a small set
     of website locations that reproduce the planted traps

Run:  python selftest.py
"""

import json
import os

from scraper import parse_detail
from matching import classify

HERE = os.path.dirname(os.path.abspath(__file__))
S = os.path.join(HERE, "samples")


def section(t):
    print("\n" + "=" * 68 + f"\n{t}\n" + "=" * 68)


# ---- A. parser -----------------------------------------------------------
section("A. scraper parses the real detail page")
with open(os.path.join(S, "community_detail_findlay.html")) as f:
    loc = parse_detail(f.read(), "/communities/bellhaven-meadows-of-findlay")
print(json.dumps(loc, indent=2))
assert loc["name"] == "Bellhaven Meadows of Findlay"
assert loc["street"] == "1800 N Blanchard St"
assert loc["city"] == "Findlay" and loc["state"] == "OH" and loc["zip"] == "45840"
assert "Assisted Living" in loc["care_offerings"] and "Memory Support" in loc["care_offerings"]
print("OK: detail page parsed correctly")


# ---- B. classifier -------------------------------------------------------
section("B. classifier on real CRM accounts + trap website locations")
with open(os.path.join(S, "accounts_bellhaven.json")) as f:
    accounts = json.load(f)["data"]

# Website locations built from the real site addresses for the trap facilities,
# plus one clean match and one that is missing from the CRM.
locations = [
    {"name": "Bellhaven Crossings of Lima", "street": "3115 N Cole St",
     "city": "Lima", "state": "OH", "zip": "45801",
     "care_offerings": ["Assisted Living"], "url": "/communities/bellhaven-crossings-of-lima"},
    {"name": "Bellhaven of Marietta", "street": "805 Colegate Drive",
     "city": "Marietta", "state": "OH", "zip": "45750",
     "care_offerings": ["Short-Term Rehabilitation & Nursing"], "url": "/x"},
    {"name": "Bellhaven of Tiffin", "street": "45 St Lawrence Dr",
     "city": "Tiffin", "state": "OH", "zip": "44883",
     "care_offerings": ["Short-Term Rehabilitation & Nursing"], "url": "/x"},
    {"name": "Bellhaven Meadows of Findlay", "street": "1800 N Blanchard St",
     "city": "Findlay", "state": "OH", "zip": "45840",
     "care_offerings": ["Assisted Living", "Memory Support"], "url": "/x"},
    {"name": "Bellhaven of Owosso", "street": "1120 W Main St",
     "city": "Owosso", "state": "MI", "zip": "48867",
     "care_offerings": ["Assisted Living"], "url": "/x"},
    {"name": "Bellhaven of Maplewood", "street": "210 Orchard Ln",
     "city": "Maplewood", "state": "OH", "zip": "44280",
     "care_offerings": ["Assisted Living"], "url": "/x"},
    {"name": "Bellhaven of Nowhere", "street": "123 Imaginary St",
     "city": "Nowhere", "state": "OH", "zip": "40000",
     "care_offerings": ["Assisted Living"], "url": "/x"},
]

proposals = classify(locations, accounts)
by = {}
for p in proposals:
    by.setdefault(p["type"], []).append(p)

for t in sorted(by):
    print(f"\n-- {t} ({len(by[t])})")
    for p in by[t]:
        print(f"   {p['summary']}")

def one(pred, label):
    hits = [p for p in proposals if pred(p)]
    assert hits, f"MISSING: {label}"
    return hits[0]

# Lima: wrong parent, AR = 0 -> direct re-parent
one(lambda p: p["type"] == "reparent_direct" and "Lima" in p["summary"], "Lima direct re-parent")
# Marietta + Tiffin: wrong parent, AR > 0 -> CHOW
one(lambda p: p["type"] == "reparent_chow" and "Marietta" in p["summary"], "Marietta CHOW")
one(lambda p: p["type"] == "reparent_chow" and "Tiffin" in p["summary"], "Tiffin CHOW")
# Findlay: orphan (no parent), AR = 0 -> direct re-parent
one(lambda p: p["type"] == "reparent_direct" and "Findlay" in p["summary"], "Findlay orphan link")
# Owosso: duplicate collapse
one(lambda p: p["type"] == "duplicate" and "Owosso" in p["summary"], "Owosso duplicate")
# Nowhere: no CRM account -> create
one(lambda p: p["type"] == "create_missing" and "Nowhere" in p["summary"], "Nowhere create")

# CHOW proposal must create-then-patch chow_current_account, never change parent of old.
chow = one(lambda p: p["type"] == "reparent_chow" and "Tiffin" in p["summary"], "Tiffin CHOW")
ops = [w["op"] for w in chow["writes"]]
assert ops == ["create", "patch"], f"CHOW write order wrong: {ops}"
assert chow["writes"][1]["fields"].get("chow_current_account") == "$new_id"
assert "parent_id" not in chow["writes"][1]["fields"], "CHOW must NOT change old parent_id"

print("\nOK: all planted cases classified correctly, CHOW handled per SOP")
print("\nSELFTEST PASSED")
