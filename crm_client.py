"""
Thin wrapper around the Bellhaven CRM sandbox API.

Only four operations are needed for this pipeline:
  - list_accounts()      GET  /accounts   (auto-paginates)
  - get_account(id)      GET  /accounts/{id}
  - update_account(...)  PATCH/accounts/{id}   (partial update)
  - create_account(...)  POST /accounts

The API token is read from the CRM_TOKEN environment variable so it is
never hard-coded into the repo.
"""

import os
import requests

BASE = os.environ.get(
    "CRM_BASE",
    "https://analyst-assessment-production.up.railway.app/api/v1",
).rstrip("/")
TOKEN = os.environ.get("CRM_TOKEN", "")


class CRMClient:
    def __init__(self, base=BASE, token=TOKEN):
        if not token:
            raise RuntimeError(
                "No API token. Run:  export CRM_TOKEN=bh_xxxxx  before running."
            )
        self.base = base.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {token}"})

    # ---- reads -----------------------------------------------------------
    def list_accounts(self, **filters):
        """Return every account matching the filters, following pagination."""
        results, page = [], 1
        while True:
            params = dict(filters)
            params["page"] = page
            params.setdefault("page_size", 100)
            r = self.session.get(f"{self.base}/accounts", params=params, timeout=30)
            r.raise_for_status()
            body = r.json()
            rows = body.get("data", [])
            results.extend(rows)
            total = body.get("total", len(results))
            size = body.get("page_size", len(rows) or 1)
            if page * size >= total or not rows:
                break
            page += 1
        return results

    def get_account(self, account_id):
        r = self.session.get(f"{self.base}/accounts/{account_id}", timeout=30)
        r.raise_for_status()
        return r.json()

    # ---- writes ----------------------------------------------------------
    def update_account(self, account_id, fields):
        """PATCH a partial set of fields onto an existing account."""
        r = self.session.patch(
            f"{self.base}/accounts/{account_id}", json=fields, timeout=30
        )
        r.raise_for_status()
        return r.json()

    def create_account(self, fields):
        """POST a new account. Returns the created account id."""
        r = self.session.post(f"{self.base}/accounts", json=fields, timeout=30)
        r.raise_for_status()
        body = r.json()
        # The API may return the account directly or wrapped in {"data": {...}}.
        if isinstance(body, dict) and "data" in body and isinstance(body["data"], dict):
            body = body["data"]
        return body.get("account_id") or body.get("id"), body
