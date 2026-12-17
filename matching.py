"""
Matching + classification.

Given the scraped website locations and the CRM accounts, produce a list of
proposed changes. Each proposal is a plain dict with:

  key        deterministic fingerprint (drives idempotency)
  type       reparent_direct | reparent_chow | duplicate | create_missing
             | name_sync | offsite_review
  account_id the existing account the change targets (None for create_missing)
  summary    one-line human description
  evidence   dict of the website-vs-CRM facts that justify it
  confidence "high" | "review"
  writes     ordered list of API operations to run on approval

Matching is ADDRESS-FIRST, not name-first, because facility names drift as
ownership changes (e.g. "Bellhaven Rehab and Nursing of Grove City" in the CRM
vs "Bellhaven Rehabilitation & Nursing of Grove City" on the site). The join
key is (street number + zip); name similarity is only a fallback.
"""

import re
from datetime import date
from difflib import SequenceMatcher

# Website care-offering vocabulary -> CRM care_type vocabulary.
CARE_MAP = {
    "assisted living": "Assisted Living",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "short-term rehabilitation and nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
}

_STREET_ABBR = {
    "street": "st", "avenue": "ave", "boulevard": "blvd", "drive": "dr",
    "road": "rd", "lane": "ln", "court": "ct", "place": "pl", "square": "sq",
    "north": "n", "south": "s", "east": "e", "west": "w",
}

TODAY = date.today().isoformat()


# --------------------------------------------------------------------------
# normalization helpers
# --------------------------------------------------------------------------
def norm_street(s):
    s = (s or "").lower()
    s = re.sub(r"[.,]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return " ".join(_STREET_ABBR.get(t, t) for t in s.split())


def street_number(s):
    m = re.match(r"\s*(\d+)", s or "")
    return m.group(1) if m else ""


def addr_key(street, zip_):
    """Street number + 5-digit zip. Empty-ish inputs give '' (never matches)."""
    num = street_number(street)
    z = (zip_ or "").strip()[:5]
    return f"{num}|{z}" if num and z else ""


def norm_name(s):
    s = (s or "").lower()
    s = s.replace("&", "and")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\b(the|of|at|a)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def name_sim(a, b):
    return SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()


def map_care(offerings):
    for o in offerings or []:
        key = o.strip().lower()
        if key in CARE_MAP:
            return CARE_MAP[key]
    return (offerings or [""])[0] if offerings else ""


def is_bellhaven(acc, parent_id):
    return ("bellhaven" in (acc.get("name", "").lower())) or (
        acc.get("parent_id") == parent_id
    )


def needs_chow(acc):
    """CHOW SOP: preserve the old account only if it has BOTH revenue history
    AND outstanding AR above zero."""
    try:
        return float(acc.get("lifetime_revenue") or 0) > 0 and float(
            acc.get("outstanding_ar") or 0
        ) > 0
    except (TypeError, ValueError):
        return False


def find_parent_id(accounts):
    for a in accounts:
        n = a.get("name", "").lower()
        if "bellhaven senior living" in n and "parent" in n:
            return a["account_id"]
    return "0015QAPLGS3FVYEEEM"  # fallback to the known Bellhaven parent id


# --------------------------------------------------------------------------
# main classifier
# --------------------------------------------------------------------------
def classify(locations, accounts):
    parent_id = find_parent_id(accounts)
    proposals = []
    consumed_losers = set()        # duplicate losers, excluded from matching
    matched_account_ids = set()    # accounts linked to a website location

    # Index accounts we care about (Bellhaven-related only).
    bellhaven_accounts = [a for a in accounts if is_bellhaven(a, parent_id)]

    # ---- 1. duplicate detection (CRM-internal, address-based) -----------
    by_key = {}
    for a in bellhaven_accounts:
        if a.get("duplicate_of_account") or a.get("status") == "Inactive":
            continue
        k = addr_key(a.get("billing_street"), a.get("billing_zip"))
        if k:
            by_key.setdefault(k, []).append(a)

    for k, group in by_key.items():
        if len(group) < 2:
            continue
        # Keep the account with billing history; tie-break on stable id.
        survivor = sorted(
            group,
            key=lambda a: (
                -float(a.get("lifetime_revenue") or 0),
                -float(a.get("outstanding_ar") or 0),
                a["account_id"],
            ),
        )[0]
        for loser in group:
            if loser["account_id"] == survivor["account_id"]:
                continue
            consumed_losers.add(loser["account_id"])
            proposals.append(
                {
                    "key": f"dup:{loser['account_id']}",
                    "type": "duplicate",
                    "account_id": loser["account_id"],
                    "summary": f"Duplicate: mark '{loser['name']}' ({loser['account_id']}) "
                    f"Inactive, points to survivor {survivor['account_id']}",
                    "confidence": "high",
                    "evidence": {
                        "loser": f"{loser['name']} ({loser['account_id']}) "
                        f"{loser['billing_street']}, {loser['billing_city']} {loser['billing_zip']}",
                        "survivor": f"{survivor['name']} ({survivor['account_id']}) "
                        f"{survivor['billing_street']}, {survivor['billing_city']} {survivor['billing_zip']}",
                        "reason": "Same street number and zip; surviving copy keeps billing history.",
                    },
                    "writes": [
                        {
                            "op": "patch",
                            "account_id": loser["account_id"],
                            "fields": {
                                "status": "Inactive",
                                "duplicate_of_account": survivor["account_id"],
                                "note": f"[{TODAY}] Duplicate of {survivor['account_id']} "
                                f"({survivor['name']}). Marked Inactive by sync.",
                            },
                        }
                    ],
                }
            )

    pool = [a for a in bellhaven_accounts if a["account_id"] not in consumed_losers]

    # ---- 2. per-website-location matching -------------------------------
    for loc in locations:
        cand, confidence = _best_match(loc, pool)

        if cand is None:
            # No CRM account for this live community -> create one.
            proposals.append(_create_proposal(loc, parent_id))
            continue

        matched_account_ids.add(cand["account_id"])

        # 2a. parent correction (with CHOW handling)
        if cand.get("parent_id") != parent_id and not cand.get("chow_current_account"):
            proposals.append(_reparent_proposal(loc, cand, parent_id, confidence))

        # 2b. name drift on a confidently matched account
        if norm_name(cand["name"]) != norm_name(loc["name"]) and name_sim(
            cand["name"], loc["name"]
        ) < 0.98:
            proposals.append(
                {
                    "key": f"name:{cand['account_id']}",
                    "type": "name_sync",
                    "account_id": cand["account_id"],
                    "summary": f"Rename '{cand['name']}' -> '{loc['name']}' (match website)",
                    "confidence": confidence,
                    "evidence": {
                        "crm_name": cand["name"],
                        "website_name": loc["name"],
                        "matched_on": f"address {loc['street']}, {loc['city']} {loc['zip']}",
                        "source": loc.get("url", ""),
                    },
                    "writes": [
                        {
                            "op": "patch",
                            "account_id": cand["account_id"],
                            "fields": {
                                "name": loc["name"],
                                "note": f"[{TODAY}] Name synced to website listing ({loc.get('url','')}).",
                            },
                        }
                    ],
                }
            )

    # ---- 3. CRM Bellhaven accounts no longer on the website --------------
    for a in pool:
        if a["account_id"] in matched_account_ids:
            continue
        if a["account_id"] == parent_id:
            continue
        if a.get("parent_id") != parent_id:
            continue  # only flag accounts currently *under* Bellhaven
        if a.get("status") in ("Inactive", "Needs Review"):
            continue
        if a.get("chow_current_account"):
            continue
        proposals.append(
            {
                "key": f"offsite:{a['account_id']}",
                "type": "offsite_review",
                "account_id": a["account_id"],
                "summary": f"Flag '{a['name']}' for review (no longer on Bellhaven website)",
                "confidence": "review",
                "evidence": {
                    "account": f"{a['name']} ({a['account_id']}) "
                    f"{a['billing_street']}, {a['billing_city']} {a['billing_zip']}",
                    "reason": "Under Bellhaven parent but no matching community found on the site "
                    f"as of {TODAY}. Possible divestiture or closure.",
                },
                "writes": [
                    {
                        "op": "patch",
                        "account_id": a["account_id"],
                        "fields": {
                            "status": "Needs Review",
                            "note": f"[{TODAY}] No matching community on Bellhaven website; "
                            f"flagged for ownership review by sync.",
                        },
                    }
                ],
            }
        )

    return proposals


# --------------------------------------------------------------------------
# matching + proposal builders
# --------------------------------------------------------------------------
def _best_match(loc, pool):
    """Return (account, confidence) or (None, None)."""
    lkey = addr_key(loc.get("street"), loc.get("zip"))
    if lkey:
        exact = [a for a in pool if addr_key(a.get("billing_street"), a.get("billing_zip")) == lkey]
        if len(exact) == 1:
            return exact[0], "high"
        if len(exact) > 1:
            # Shouldn't happen (duplicates already collapsed); pick best name.
            return max(exact, key=lambda a: name_sim(a["name"], loc["name"])), "high"

    # Fallback: same zip + similar name (handles PO-box vs physical address).
    zc = [a for a in pool if (a.get("billing_zip") or "")[:5] == (loc.get("zip") or "")[:5] and loc.get("zip")]
    zc = [a for a in zc if name_sim(a["name"], loc["name"]) >= 0.6]
    if zc:
        best = max(zc, key=lambda a: name_sim(a["name"], loc["name"]))
        return best, "review"

    # Last resort: same city/state + strong name similarity.
    cc = [
        a
        for a in pool
        if (a.get("billing_city") or "").lower() == (loc.get("city") or "").lower()
        and (a.get("billing_state") or "").upper() == (loc.get("state") or "").upper()
        and name_sim(a["name"], loc["name"]) >= 0.7
    ]
    if cc:
        return max(cc, key=lambda a: name_sim(a["name"], loc["name"])), "review"

    return None, None


def _reparent_proposal(loc, cand, parent_id, confidence):
    old_parent = cand.get("parent_name") or "(none)"
    if needs_chow(cand):
        new_fields = {
            "name": loc["name"],
            "parent_id": parent_id,
            "billing_street": loc.get("street", ""),
            "billing_city": loc.get("city", ""),
            "billing_state": loc.get("state", ""),
            "billing_zip": loc.get("zip", ""),
            "care_type": map_care(loc.get("care_offerings")),
            "phone": loc.get("phone", ""),
            "status": "Active",
            "note": f"[{TODAY}] CHOW: new account under Bellhaven for facility "
            f"previously tracked as {cand['account_id']} ({cand['name']}).",
        }
        return {
            "key": f"reparent:{cand['account_id']}",
            "type": "reparent_chow",
            "account_id": cand["account_id"],
            "summary": f"CHOW '{loc['name']}': create new account under Bellhaven, "
            f"preserve old (has revenue + open AR)",
            "confidence": confidence,
            "evidence": {
                "facility": f"{loc['name']} — {loc['street']}, {loc['city']} {loc['zip']}",
                "old_account": f"{cand['name']} ({cand['account_id']})",
                "old_parent": old_parent,
                "lifetime_revenue": cand.get("lifetime_revenue"),
                "outstanding_ar": cand.get("outstanding_ar"),
                "rule": "Revenue history AND open AR > 0 -> preserve old account, "
                "create new under correct parent, link via chow_current_account.",
                "source": loc.get("url", ""),
            },
            "writes": [
                {"op": "create", "fields": new_fields, "capture": "new_id"},
                {
                    "op": "patch",
                    "account_id": cand["account_id"],
                    "fields": {
                        "chow_current_account": "$new_id",
                        "note": f"[{TODAY}] CHOW: superseded by new Bellhaven account "
                        f"(see chow_current_account). Old account preserved for billing.",
                    },
                },
            ],
        }
    # Direct re-parent (no revenue, or no open AR, or an orphan).
    return {
        "key": f"reparent:{cand['account_id']}",
        "type": "reparent_direct",
        "account_id": cand["account_id"],
        "summary": f"Re-parent '{cand['name']}' to Bellhaven (was: {old_parent})",
        "confidence": confidence,
        "evidence": {
            "facility": f"{loc['name']} — {loc['street']}, {loc['city']} {loc['zip']}",
            "account": f"{cand['name']} ({cand['account_id']})",
            "old_parent": old_parent,
            "lifetime_revenue": cand.get("lifetime_revenue"),
            "outstanding_ar": cand.get("outstanding_ar"),
            "rule": "No revenue, or no open AR -> safe to re-parent the existing account directly.",
            "source": loc.get("url", ""),
        },
        "writes": [
            {
                "op": "patch",
                "account_id": cand["account_id"],
                "fields": {
                    "parent_id": parent_id,
                    "note": f"[{TODAY}] Re-parented to Bellhaven Senior Living based on "
                    f"website listing ({loc.get('url','')}).",
                },
            }
        ],
    }


def _create_proposal(loc, parent_id):
    fields = {
        "name": loc["name"],
        "parent_id": parent_id,
        "billing_street": loc.get("street", ""),
        "billing_city": loc.get("city", ""),
        "billing_state": loc.get("state", ""),
        "billing_zip": loc.get("zip", ""),
        "care_type": map_care(loc.get("care_offerings")),
        "phone": loc.get("phone", ""),
        "status": "Active",
        "note": f"[{TODAY}] Created from Bellhaven website listing ({loc.get('url','')}); "
        f"no existing CRM account found.",
    }
    return {
        "key": f"create:{addr_key(loc.get('street'), loc.get('zip')) or loc['name'].lower()}",
        "type": "create_missing",
        "account_id": None,
        "summary": f"Create new Bellhaven account for '{loc['name']}' ({loc.get('city','')})",
        "confidence": "high",
        "evidence": {
            "facility": f"{loc['name']} — {loc['street']}, {loc['city']} {loc['zip']}",
            "care_offerings": ", ".join(loc.get("care_offerings", [])),
            "reason": "Live community on the website with no matching CRM account.",
            "source": loc.get("url", ""),
        },
        "writes": [{"op": "create", "fields": fields}],
    }
