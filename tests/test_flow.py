"""The whole trip of an invoice, over simulated AWS and a fake HubSpot."""

import json
import os
import time

import boto3
import pytest

from invoice_sync import api, store, worker
from invoice_sync.demo import build_invoice
from invoice_sync.security import sign
from scripts.run_local import MAX_DELIVERIES, deliver_once

pytestmark = pytest.mark.usefixtures("cloud")


def call(method, path, body="", headers=None):
    result = api.handler({
        "rawPath": path, "requestContext": {"http": {"method": method}}, "headers": headers or {}, "body": body,
    }, None)
    return result["statusCode"], json.loads(result["body"])


def webhook(event_id="evt-1", document=None, secret="local-secret", timestamp=None):
    body = json.dumps({"id": event_id, "document": document or build_invoice(1001)})
    timestamp = timestamp or str(int(time.time()))
    headers = {"x-webhook-timestamp": timestamp, "x-webhook-signature": sign(secret, timestamp, body)}
    return call("POST", "/webhooks/invoices", body, headers)


def make_visible():
    """Skip the waiting time between attempts."""
    from moto.backends import get_backend

    backend = get_backend("sqs")["123456789012"]["us-east-1"]
    for message in backend.queues["invoice-sync"]._messages:
        message.visible_at = 0


def waiting(url):
    names = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
    attributes = boto3.client("sqs").get_queue_attributes(QueueUrl=os.environ[url], AttributeNames=names)["Attributes"]
    return sum(int(n) for n in attributes.values())


def drain():
    for _ in range(MAX_DELIVERIES + 2):
        make_visible()
        deliver_once(worker)


def statuses(event_id="webhook#evt-1"):
    return [step["status"] for step in store.get(event_id)["history"]]


def use_hubspot():
    boto3.client("ssm").put_parameter(Name="/invoice-sync/hubspot-token", Value="key-123", Type="SecureString")


def test_invoice_reaches_hubspot(hubspot):
    use_hubspot()
    assert webhook() == (202, {"result": "accepted", "message": "Saved. It will be processed in a moment."})
    drain()
    assert statuses() == ["received", "synced"]
    contact, deal, link = hubspot["calls"]
    assert contact[1].endswith("/0-1/batch/upsert") and contact[3] == "Bearer key-123"
    assert deal[2]["inputs"][0]["idProperty"] == "invoice_number"
    properties = deal[2]["inputs"][0]["properties"]
    assert (properties["pipeline"], properties["dealstage"]) == ("default", "1521939809")
    assert link[0] == "PUT" and "/deal/101/associations/default/contact/100" in link[1]
    assert waiting("QUEUE_URL") == waiting("DEAD_LETTER_URL") == 0


def test_same_event_many_times_is_processed_once(hubspot):
    use_hubspot()
    answers = [webhook()[0] for _ in range(3)]
    drain()
    assert webhook()[1]["result"] == "duplicate"
    drain()
    assert answers == [202, 202, 202]
    assert statuses().count("synced") == 1
    assert len(hubspot["calls"]) == 3  # contact, deal and link, only once


def test_only_one_worker_wins():
    webhook()
    assert store.claim("webhook#evt-1") is not None
    with pytest.raises(store.Busy):
        store.claim("webhook#evt-1")


def test_event_is_recovered_after_a_crash(monkeypatch):
    webhook()
    store.claim("webhook#evt-1")  # a worker takes it and dies
    real_time = time.time
    monkeypatch.setattr(store.time, "time", lambda: real_time() + store.LEASE_SECONDS + 1)
    assert store.claim("webhook#evt-1")["attempts"] == 2


def test_sender_can_retry_if_queueing_failed(monkeypatch):
    queue = os.environ["QUEUE_URL"]
    monkeypatch.setenv("QUEUE_URL", queue + "-missing")
    assert webhook()[0] == 500
    monkeypatch.setenv("QUEUE_URL", queue)
    assert webhook()[0] == 202
    drain()
    assert statuses()[-1] == "synced"


def test_wrong_total_is_rejected_without_retries(hubspot):
    use_hubspot()
    webhook(document=build_invoice(1001, wrong_total=True))
    drain()
    assert statuses() == ["received", "rejected"]
    assert hubspot["calls"] == [] and waiting("QUEUE_URL") == 0


def test_temporary_failures_are_retried(hubspot):
    use_hubspot()
    hubspot["answers"] = [(503, {}, {}), (429, {"Retry-After": "7"}, {})]
    webhook()
    drain()
    assert statuses() == ["received", "retrying", "retrying", "synced"]
    messages = [step["message"] for step in store.get("webhook#evt-1")["history"]]
    assert "Next attempt in 30 seconds" in messages[1] and "Next attempt in 7 seconds" in messages[2]


def test_long_outage_ends_in_the_error_queue_and_can_be_repaired(hubspot):
    use_hubspot()
    hubspot["answers"] = [(500, {}, {})] * MAX_DELIVERIES
    webhook()
    drain()
    assert statuses() == ["received"] + ["retrying"] * (MAX_DELIVERIES - 1) + ["failed"]
    assert waiting("QUEUE_URL") == 0 and waiting("DEAD_LETTER_URL") == 1

    # HubSpot is back: the message returns to the main queue, as the redrive command does.
    sqs = boto3.client("sqs")
    message = sqs.receive_message(QueueUrl=os.environ["DEAD_LETTER_URL"])["Messages"][0]
    sqs.send_message(QueueUrl=os.environ["QUEUE_URL"], MessageBody=message["Body"])
    drain()
    assert statuses()[-1] == "synced"


def test_permanent_rejection_goes_straight_to_the_error_queue(hubspot):
    use_hubspot()
    hubspot["answers"] = [(400, {}, {"message": "Property does not exist"})]
    webhook()
    drain()
    assert statuses() == ["received", "failed"]
    assert "Property does not exist" in store.get("webhook#evt-1")["history"][-1]["message"]
    assert len(hubspot["calls"]) == 1 and waiting("DEAD_LETTER_URL") == 1


def test_account_without_a_won_stage(hubspot):
    use_hubspot()
    hubspot["pipelines"] = [{"id": "default", "stages": [{"id": "1", "metadata": {"probability": "0.5"}}]}]
    webhook()
    drain()
    assert statuses() == ["received", "failed"] and hubspot["calls"] == []


def test_long_hubspot_errors_are_shortened(hubspot):
    use_hubspot()
    nested = 'Property values were not valid: [{"isValid":false,"message":"x is not a valid stage","error":"INVALID"}]'
    hubspot["answers"] = [(400, {}, {"message": nested})]
    webhook()
    drain()
    message = store.get("webhook#evt-1")["history"][-1]["message"]
    assert message == "HubSpot answered 400: x is not a valid stage. Moved to the error queue."


def test_errors_inside_a_successful_answer(hubspot):
    use_hubspot()
    hubspot["answers"] = [(207, {}, {"results": [], "errors": [{"message": "Bad email"}]})]
    webhook()
    drain()
    assert statuses()[-1] == "failed" and "Bad email" in store.get("webhook#evt-1")["history"][-1]["message"]


def test_unsigned_or_invalid_requests_are_refused():
    assert call("POST", "/webhooks/invoices", "{}")[0] == 401
    assert webhook(secret="guess")[0] == 401
    assert webhook(timestamp=str(int(time.time()) - 301))[0] == 401
    assert webhook(event_id="")[0] == 400
    assert webhook(document="x" * 60_000)[0] == 413
    assert waiting("QUEUE_URL") == 0


@pytest.mark.parametrize("scenario, expected", [
    ("normal", ["received", "synced"]),
    ("duplicate", ["received", "repeated", "synced"]),
    ("wrong_total", ["received", "rejected"]),
    ("crm_down", ["received", "retrying", "retrying", "synced"]),
])
def test_demo_scenarios(scenario, expected):
    status, run = call("POST", "/demo", json.dumps({"scenario": scenario}))
    assert status == 202
    drain()
    status, state = call("GET", f"/demo/{run['id']}")
    assert status == 200 and [step["status"] for step in state["history"]] == expected


def test_demo_has_a_daily_limit(monkeypatch):
    monkeypatch.setattr(api, "DEMO_RUNS_PER_DAY", 2)
    body = json.dumps({"scenario": "normal"})
    assert [call("POST", "/demo", body)[0] for _ in range(3)] == [202, 202, 429]


def test_real_webhooks_are_not_public():
    webhook()
    assert call("GET", "/demo/evt-1")[0] == 404
    assert call("GET", "/demo/webhook#evt-1")[0] == 404


def test_other_routes():
    assert call("GET", "/health") == (200, {"status": "ok"})
    assert call("GET", "/nothing")[0] == 404
    assert call("POST", "/demo", '{"scenario": "x"}')[0] == 400
    page = api.handler({"rawPath": "/", "requestContext": {"http": {"method": "GET"}}, "headers": {}}, None)
    assert page["statusCode"] == 200 and "Every invoice" in page["body"]
