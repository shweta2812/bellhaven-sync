"""
Local review app.

Shows each pending proposal with its supporting evidence. The reviewer clicks
Approve or Reject. Approving executes the proposal's writes against the CRM API
(create-then-patch for CHOW cases, with the new account id captured and
substituted). Nothing is written without an explicit approval. Every decision
is recorded in data/decisions.json so re-runs skip it.

Run:   python review_app.py
Open:  http://127.0.0.1:5000
"""

import json
import os
from datetime import datetime, timezone

from flask import Flask, redirect, request, url_for
from crm_client import CRMClient

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
PROPOSALS_FILE = os.path.join(DATA, "proposals.json")
DECISIONS_FILE = os.path.join(DATA, "decisions.json")

app = Flask(__name__)

TYPE_COLORS = {
    "reparent_direct": "#2E5D50",
    "reparent_chow": "#9B2D20",
    "duplicate": "#7A5C00",
    "create_missing": "#1F5673",
    "name_sync": "#4A4A8A",
    "offsite_review": "#6d6a5e",
}


def load(path, default):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)


def apply_writes(client, writes):
    """Execute a proposal's writes in order; substitute $new_id from a create."""
    new_id = None
    results = []
    for w in writes:
        fields = {
            k: (new_id if v == "$new_id" else v) for k, v in w.get("fields", {}).items()
        }
        if w["op"] == "create":
            created_id, _ = client.create_account(fields)
            if w.get("capture") == "new_id":
                new_id = created_id
            results.append({"op": "create", "account_id": created_id})
        elif w["op"] == "patch":
            client.update_account(w["account_id"], fields)
            results.append({"op": "patch", "account_id": w["account_id"]})
    return results


def pending_proposals():
    proposals = load(PROPOSALS_FILE, [])
    decisions = load(DECISIONS_FILE, {})
    return [p for p in proposals if p["key"] not in decisions], decisions


# --------------------------------------------------------------------------
# views
# --------------------------------------------------------------------------
PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>Bellhaven CRM review queue</title>
<style>
 body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#f4f2ec;color:#2b2b26;margin:0}}
 header{{background:#2E5D50;color:#fff;padding:18px 28px}}
 header h1{{margin:0;font-size:20px;font-weight:600}}
 .wrap{{max-width:900px;margin:0 auto;padding:24px}}
 .count{{color:#6d6a5e;font-size:14px;margin:4px 0 20px}}
 .card{{background:#fff;border:1px solid #e4dfd2;border-radius:8px;padding:16px 20px;margin:0 0 16px}}
 .tag{{display:inline-block;color:#fff;font-size:11px;font-weight:700;letter-spacing:.04em;
       text-transform:uppercase;padding:3px 9px;border-radius:4px}}
 .conf{{font-size:11px;color:#8a8574;margin-left:8px}}
 .sum{{font-size:16px;font-weight:600;margin:10px 0}}
 table{{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0 14px}}
 td{{padding:4px 8px;vertical-align:top;border-bottom:1px solid #f0ece0}}
 td.k{{color:#8a8574;white-space:nowrap;width:150px;text-transform:uppercase;font-size:11px;letter-spacing:.04em}}
 form{{display:inline}}
 button{{font-size:14px;font-weight:600;border:0;border-radius:6px;padding:9px 18px;cursor:pointer}}
 .ok{{background:#2E5D50;color:#fff}} .no{{background:#eee;color:#555;margin-left:8px}}
 .empty{{background:#fff;border:1px dashed #cfc9b8;border-radius:8px;padding:40px;text-align:center;color:#6d6a5e}}
 .writes{{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:#555;background:#faf8f2;
          border-left:3px solid #c9a227;padding:8px 12px;margin:0 0 12px;white-space:pre-wrap}}
</style></head><body>
<header><h1>Bellhaven CRM &mdash; review queue</h1></header>
<div class="wrap">
<div class="count">{count} pending &middot; {decided} already decided</div>
{body}
</div></body></html>"""


def render_card(p):
    color = TYPE_COLORS.get(p["type"], "#555")
    rows = "".join(
        f"<tr><td class='k'>{k}</td><td>{_fmt(v)}</td></tr>"
        for k, v in p.get("evidence", {}).items()
    )
    writes = "\n".join(_describe_write(w) for w in p.get("writes", []))
    return f"""
    <div class="card">
      <span class="tag" style="background:{color}">{p['type'].replace('_',' ')}</span>
      <span class="conf">confidence: {p.get('confidence','')}</span>
      <div class="sum">{p['summary']}</div>
      <table>{rows}</table>
      <div class="writes">{writes}</div>
      <form method="post" action="{url_for('decide')}">
        <input type="hidden" name="key" value="{p['key']}">
        <button class="ok" name="action" value="approve">Approve &amp; write</button>
        <button class="no" name="action" value="reject">Reject</button>
      </form>
    </div>"""


def _fmt(v):
    return "" if v is None else str(v)


def _describe_write(w):
    if w["op"] == "create":
        return f"CREATE account  {json.dumps(w['fields'], ensure_ascii=False)}"
    return f"PATCH {w['account_id']}  {json.dumps(w['fields'], ensure_ascii=False)}"


@app.route("/")
def index():
    pend, decisions = pending_proposals()
    if not pend:
        body = "<div class='empty'>Review queue is empty. Every proposal has been decided.</div>"
    else:
        body = "".join(render_card(p) for p in pend)
    return PAGE.format(count=len(pend), decided=len(decisions), body=body)


@app.route("/decide", methods=["POST"])
def decide():
    key = request.form["key"]
    action = request.form["action"]
    proposals = load(PROPOSALS_FILE, [])
    decisions = load(DECISIONS_FILE, {})
    prop = next((p for p in proposals if p["key"] == key), None)
    if prop and key not in decisions:
        record = {"decision": action, "decided_at": datetime.now(timezone.utc).isoformat()}
        if action == "approve":
            client = CRMClient()
            record["result"] = apply_writes(client, prop.get("writes", []))
        decisions[key] = record
        save(DECISIONS_FILE, decisions)
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True, port=5050)
