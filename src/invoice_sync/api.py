"""First function: receives webhooks, saves them and answers right away.

    GET  /                    demo page
    GET  /health              is the function running?
    POST /webhooks/invoices   signed webhook from the billing system
    POST /demo                send a synthetic invoice from the demo page
    GET  /demo/{event_id}     progress of a demo invoice
"""

import base64
import json
import logging
import random
import time
import uuid
from pathlib import Path

from invoice_sync import demo, store
from invoice_sync.aws import client, secret, setting
from invoice_sync.security import is_authentic

log = logging.getLogger()
log.setLevel(logging.INFO)

PAGE = Path(__file__).with_name("page.html")
MAX_BODY_BYTES = 50_000
DEMO_RUNS_PER_DAY = 300
SCENARIOS = {
    "normal": {},
    "duplicate": {"copies": 2},
    "wrong_total": {"wrong_total": True},
    "crm_down": {"simulated_failures": 2},
}
PAGE_HEADERS = {
    "content-type": "text/html; charset=utf-8",
    "x-content-type-options": "nosniff",
    "content-security-policy": (
        "default-src 'none'; connect-src 'self'; img-src data:; script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


def answer(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }


def handler(event, context):
    method, path = event["requestContext"]["http"]["method"], event["rawPath"]
    try:
        if method == "GET" and path == "/":
            return {"statusCode": 200, "headers": PAGE_HEADERS, "body": PAGE.read_text(encoding="utf-8")}
        if method == "GET" and path == "/health":
            return answer(200, {"status": "ok"})
        if method == "POST" and path == "/webhooks/invoices":
            return receive_webhook(event)
        if method == "POST" and path == "/demo":
            return start_demo(event)
        if method == "GET" and path.startswith("/demo/"):
            return show_demo(path.removeprefix("/demo/"))
        return answer(404, {"error": "Not found."})
    except Exception:
        # A 500 tells the sender to deliver the webhook again, so nothing is lost.
        log.exception("Unexpected error in %s %s", method, path)
        return answer(500, {"error": "Something failed on our side. Send the request again."})


def read_body(event) -> str | None:
    """Return the request body as text, or None if it is too large or not text."""
    body = event.get("body") or ""
    try:
        raw = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode()
        return raw.decode("utf-8") if len(raw) <= MAX_BODY_BYTES else None
    except ValueError:
        return None


def receive_webhook(event) -> dict:
    webhook_secret = secret("webhook-secret")
    if webhook_secret is None:
        return answer(503, {"error": "The webhook secret is not configured yet."})
    body = read_body(event)
    if body is None:
        return answer(413, {"error": f"The body must be UTF-8 text of up to {MAX_BODY_BYTES} bytes."})
    headers = event["headers"]
    timestamp, signature = headers.get("x-webhook-timestamp", ""), headers.get("x-webhook-signature", "")
    if not is_authentic(webhook_secret, timestamp, body, signature, int(time.time())):
        return answer(401, {"error": "The signature is missing, wrong or too old."})

    try:
        payload = json.loads(body)
        event_id, document = payload["id"], payload["document"]
    except (ValueError, KeyError, TypeError):
        event_id = document = None
    if not (isinstance(event_id, str) and 1 <= len(event_id) <= 200 and isinstance(document, str) and document):
        return answer(400, {"error": 'Send JSON with two texts: "id" (up to 200 characters) and "document".'})
    # The prefix keeps senders from touching demo events or internal records.
    return accept(f"webhook#{event_id}", document)


def accept(event_id: str, document: str, **options) -> dict:
    """Save the event and queue it. Safe to call many times with the same event."""
    if not store.create(event_id, document, **options):
        store.note_repeat(event_id)
        # Still "received" means an earlier attempt may have stopped before queueing it.
        # Queueing it twice is harmless: the worker lets only one copy through.
        if store.get(event_id)["status"] != "received":
            return answer(200, {"result": "duplicate", "message": "Already received. Nothing to do."})
    client("sqs").send_message(QueueUrl=setting("QUEUE_URL"), MessageBody=json.dumps({"event_id": event_id}))
    return answer(202, {"result": "accepted", "message": "Saved. It will be processed in a moment."})


def start_demo(event) -> dict:
    try:
        scenario = SCENARIOS[json.loads(read_body(event) or "{}")["scenario"]]
    except (ValueError, KeyError, TypeError):
        return answer(400, {"error": f"Choose a scenario: {', '.join(SCENARIOS)}."})
    if not store.take_demo_slot(DEMO_RUNS_PER_DAY):
        return answer(429, {"error": "The demo reached its limit for today. It opens again at midnight UTC."})

    document = demo.build_invoice(random.choice(demo.INVOICE_NUMBERS), scenario.get("wrong_total", False))
    demo_id = str(uuid.uuid4())
    for _ in range(scenario.get("copies", 1)):
        accept(f"demo#{demo_id}", document, demo=True, simulated_failures=scenario.get("simulated_failures", 0))
    return answer(202, {"id": demo_id, "document": document, "sent": scenario.get("copies", 1)})


def show_demo(demo_id: str) -> dict:
    # Only demo events are public. Real webhooks can hold customer data.
    event = store.get(f"demo#{demo_id}")
    if event is None:
        return answer(404, {"error": "That demo invoice was not found. They are kept for one day."})
    return answer(200, {"status": event["status"], "attempts": int(event["attempts"]), "history": event["history"]})
