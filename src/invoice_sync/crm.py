"""Sends invoices to HubSpot as deals linked to a contact.

Every call is safe to repeat. The contact is matched by email and the deal by invoice
number, so sending the same invoice again updates it instead of creating a copy.
"""

import json
import os
import re
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 10
VERSION = "2026-09"
DEAL_KEY = "invoice_number"  # custom deal property with unique values (scripts/hubspot_setup.py)
_won_stages: dict[tuple[str, str], tuple[str, str]] = {}


class CrmUnavailable(Exception):
    """A temporary problem: the same request may work later."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class CrmRejected(Exception):
    """A permanent problem: sending the same request again would fail again."""


class SimulatedCrm:
    """Used until a HubSpot key is configured."""

    name = "simulated CRM"

    def sync(self, invoice: dict) -> str:
        return f"SIM-{invoice['invoice_number']}"


class HubSpot:
    name = "HubSpot"

    def __init__(self, token: str):
        self.token = token
        self.base_url = os.environ.get("HUBSPOT_URL", "https://api.hubapi.com")

    def sync(self, invoice: dict) -> str:
        pipeline, stage = self.won_stage()
        contact_id = self._upsert("0-1", "email", invoice["email"], {
            "email": invoice["email"],
            "company": invoice["customer"],
        })
        deal_id = self._upsert("0-3", DEAL_KEY, invoice["invoice_number"], {
            DEAL_KEY: invoice["invoice_number"],
            "dealname": f"{invoice['invoice_number']} {invoice['customer']}",
            "amount": str(invoice["total"]),
            "closedate": f"{invoice['issue_date']}T00:00:00Z",
            "pipeline": pipeline,
            "dealstage": stage,
            "description": f"Total {invoice['total']} {invoice['currency']}, due {invoice['due_date']}.",
        })
        self.request("PUT", f"/crm/objects/{VERSION}/deal/{deal_id}/associations/default/contact/{contact_id}")
        return deal_id

    def won_stage(self) -> tuple[str, str]:
        """Return the pipeline and stage for a sale that was won. The IDs differ in each account."""
        account = (self.base_url, self.token)
        if account not in _won_stages:
            pipelines = self.request("GET", f"/crm/pipelines/{VERSION}/0-3").get("results", [])
            # The default pipeline goes first, if the account has one.
            for pipeline in sorted(pipelines, key=lambda p: p["id"] != "default"):
                for stage in pipeline["stages"]:
                    if float(stage.get("metadata", {}).get("probability") or 0) == 1:
                        _won_stages.setdefault(account, (pipeline["id"], stage["id"]))
            if account not in _won_stages:
                raise CrmRejected("HubSpot has no deal stage with a 100% probability.")
        return _won_stages[account]

    def _upsert(self, object_type: str, key: str, value: str, properties: dict) -> str:
        answer = self.request("POST", f"/crm/objects/{VERSION}/{object_type}/batch/upsert", {
            "inputs": [{"id": value, "idProperty": key, "properties": properties}],
        })
        if not answer.get("results"):  # HubSpot can answer "success" and list the errors inside
            errors = answer.get("errors") or [{}]
            raise CrmRejected(errors[0].get("message", "HubSpot did not save the record."))
        return answer["results"][0]["id"]

    def request(self, method: str, path: str, payload: dict | None = None) -> dict:
        request = urllib.request.Request(
            self.base_url + path,
            method=method,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            detail = self._message(error)
            if error.code == 429 or error.code >= 500:
                wait = error.headers.get("Retry-After", "")
                raise CrmUnavailable(f"HubSpot answered {error.code}.", int(wait) if wait.isdigit() else None) from None
            if error.code in (401, 403):
                # Retried on purpose: someone can fix the key without losing invoices.
                raise CrmUnavailable(f"HubSpot refused the key ({error.code}).") from None
            raise CrmRejected(f"HubSpot answered {error.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise CrmUnavailable("HubSpot did not answer in time.") from None

    @staticmethod
    def _message(error: urllib.error.HTTPError) -> str:
        try:
            message = json.loads(error.read()).get("message", "no details")
            # HubSpot sometimes puts the useful sentence inside another JSON text.
            inner = re.search(r'"message":"([^"]+)"', message)
            return (inner.group(1) if inner else message)[:300]
        except (ValueError, AttributeError):
            return "no details"
