"""Second function: takes events from the queue, validates them and sends them to the CRM."""

import json
import logging

from invoice_sync import store
from invoice_sync.aws import client, secret, setting
from invoice_sync.crm import CrmRejected, CrmUnavailable, HubSpot, SimulatedCrm
from invoice_sync.extract import extract
from invoice_sync.validate import validate

log = logging.getLogger()
log.setLevel(logging.INFO)

MAX_WAIT_SECONDS = 900


class TryLater(Exception):
    """Leaves the message in the queue, to be delivered again after `wait` seconds."""

    def __init__(self, wait: int):
        super().__init__(f"retry in {wait}s")
        self.wait = wait


def handler(event, context):
    """Process a batch. Only the messages listed in the answer go back to the queue."""
    failures = []
    for message in event["Records"]:
        try:
            process(json.loads(message["body"])["event_id"], int(message["attributes"]["ApproximateReceiveCount"]))
        except TryLater as later:
            client("sqs").change_message_visibility(
                QueueUrl=setting("QUEUE_URL"), ReceiptHandle=message["receiptHandle"], VisibilityTimeout=later.wait
            )
            failures.append({"itemIdentifier": message["messageId"]})
        except Exception:
            log.exception("Unexpected error in message %s", message["messageId"])
            failures.append({"itemIdentifier": message["messageId"]})
    return {"batchItemFailures": failures}


def process(event_id: str, delivery: int) -> None:
    try:
        event = store.claim(event_id)
    except store.Busy:
        raise TryLater(10) from None
    if event is None:
        log.info("%s was already finished", event_id)
        return

    try:
        invoice = extract(event["document"])
        problems = validate(invoice)
        if problems:
            store.record(event_id, "rejected", " ".join(problems))
            return

        if event["attempts"] <= event["simulated_failures"]:
            raise CrmUnavailable("The CRM is down (simulated for this demo).")

        token = secret("hubspot-token")
        crm = HubSpot(token) if token else SimulatedCrm()
        record_id = crm.sync(invoice)
        store.record(
            event_id, "synced",
            f"{invoice['invoice_number']} saved in the {crm.name} for {invoice['total']:,.2f} {invoice['currency']}.",
            crm_id=record_id,
        )
    except CrmUnavailable as problem:
        retry_or_give_up(event, delivery, str(problem), problem.retry_after)
    except CrmRejected as problem:
        store.record(event_id, "failed", f"{str(problem).rstrip('.')}. Moved to the error queue.")
        client("sqs").send_message(QueueUrl=setting("DEAD_LETTER_URL"), MessageBody=json.dumps({"event_id": event_id}))
    except Exception:
        log.exception("Unexpected error in event %s", event_id)
        retry_or_give_up(event, delivery, "Unexpected error.")


def retry_or_give_up(event: dict, delivery: int, problem: str, wait: int | None = None) -> None:
    if delivery >= int(setting("MAX_DELIVERIES")):
        store.record(event["event_id"], "failed", f"{problem} Gave up after {delivery} attempts. Moved to the error queue.")
        raise TryLater(0)  # SQS moves it to the error queue instead of delivering it again
    if wait is None:
        # Each wait doubles, so a system that is down gets time to recover.
        wait = (3 if event["demo"] else 30) * 2 ** (delivery - 1)
    wait = max(1, min(wait, MAX_WAIT_SECONDS))
    store.record(event["event_id"], "retrying", f"{problem} Next attempt in {wait} seconds.")
    raise TryLater(wait)
