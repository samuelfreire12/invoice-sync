"""Sends invoices to HubSpot as deals linked to a contact.

Every call is safe to repeat. The contact is matched by email and the deal by invoice
number, so sending the same invoice again updates it instead of creating a copy.
"""

import json
import os
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 10
VERSION = "2026-09"
DEAL_KEY = "invoice_number"  # custom deal property with unique values (scripts/hubspot_setup.py)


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
        contact_id = self._upsert("0-1", "email", invoice["email"], {
            "email": invoice["email"],
            "company": invoice["customer"],
        })
        deal_id = self._upsert("0-3", DEAL_KEY, invoice["invoice_number"], {
            DEAL_KEY: invoice["invoice_number"],
            "dealname": f"{invoice['invoice_number']} {invoice['customer']}",
            "amount": str(invoice["total"]),
            "closedate": f"{invoice['issue_date']}T00:00:00Z",
            "pipeline": "default",
            "dealstage": "closedwon",
            "description": f"Total {invoice['total']} {invoice['currency']}, due {invoice['due_date']}.",
        })
        self.request("PUT", f"/crm/objects/{VERSION}/deal/{deal_id}/associations/default/contact/{contact_id}")
        return deal_id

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
            return json.loads(error.read()).get("message", "no details")[:300]
        except (ValueError, AttributeError):
            return "no details"
