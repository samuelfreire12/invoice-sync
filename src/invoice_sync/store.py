"""The record of every event, in DynamoDB.

Conditional writes are what make the system safe: DynamoDB checks and writes in one step,
so two copies of the same event can never both win.

Statuses: received -> processing -> synced | rejected | retrying -> ... -> failed
"""

import time
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

from invoice_sync.aws import setting

LEASE_SECONDS = 60  # longer than the worker can run, so an expired lease means it crashed
KEEP_DAYS = 30
FINISHED = {"synced", "rejected"}


class Busy(Exception):
    """Another worker is processing this event right now."""


def _table():
    return boto3.resource("dynamodb").Table(setting("TABLE"))


def _step(status: str, message: str) -> dict:
    return {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "status": status, "message": message}


def _is_conflict(error: ClientError) -> bool:
    return error.response["Error"]["Code"] == "ConditionalCheckFailedException"


def create(event_id: str, document: str, demo: bool = False, simulated_failures: int = 0) -> bool:
    """Save a new event. Return False if it was already there."""
    try:
        _table().put_item(
            Item={
                "event_id": event_id,
                "status": "received",
                "document": document,
                "demo": demo,
                "simulated_failures": simulated_failures,
                "attempts": 0,
                "history": [_step("received", "Saved." if demo else "Signature checked and saved.")],
                "expires_at": int(time.time()) + (1 if demo else KEEP_DAYS) * 86_400,
            },
            ConditionExpression=Attr("event_id").not_exists(),
        )
        return True
    except ClientError as error:
        if _is_conflict(error):
            return False
        raise


def get(event_id: str) -> dict | None:
    return _table().get_item(Key={"event_id": event_id}, ConsistentRead=True).get("Item")


def claim(event_id: str) -> dict | None:
    """Reserve an event for processing. Return None if there is nothing left to do."""
    now = int(time.time())
    try:
        response = _table().update_item(
            Key={"event_id": event_id},
            UpdateExpression="SET #status = :processing, lease_until = :lease ADD attempts :one",
            ConditionExpression=(
                "#status IN (:received, :retrying, :failed) OR (#status = :processing AND lease_until < :now)"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":processing": "processing", ":received": "received", ":retrying": "retrying", ":failed": "failed",
                ":lease": now + LEASE_SECONDS, ":now": now, ":one": 1,
            },
            ReturnValues="ALL_NEW",
        )
        return response["Attributes"]
    except ClientError as error:
        if not _is_conflict(error):
            raise
    event = get(event_id)
    if event is None:
        raise LookupError(f"Event {event_id} is not in the table.")
    if event["status"] in FINISHED:
        return None
    raise Busy(event_id)


def record(event_id: str, status: str, message: str, **fields) -> None:
    """Move an event to a new status and add a line to its history."""
    names = {"#status": "status", "#history": "history"} | {f"#{name}": name for name in fields}
    values = {":status": status, ":step": [_step(status, message)]} | {f":{name}": v for name, v in fields.items()}
    assignments = ["#status = :status", "#history = list_append(#history, :step)"]
    assignments += [f"#{name} = :{name}" for name in fields]
    _table().update_item(
        Key={"event_id": event_id},
        UpdateExpression="SET " + ", ".join(assignments),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def note_repeat(event_id: str) -> None:
    """Write in the history that the same event arrived again. Stops at 50 lines."""
    message = "The same event arrived again. It is only processed once."
    try:
        _table().update_item(
            Key={"event_id": event_id},
            UpdateExpression="SET history = list_append(history, :step)",
            ConditionExpression=Attr("history").size().lt(50),
            ExpressionAttributeValues={":step": [_step("repeated", message)]},
        )
    except ClientError as error:
        if not _is_conflict(error):
            raise


def take_demo_slot(limit: int) -> bool:
    """Count today's demo runs. Return False when the daily limit is reached."""
    day = datetime.now(timezone.utc).date().isoformat()
    try:
        _table().update_item(
            Key={"event_id": f"demo-count#{day}"},
            UpdateExpression="SET expires_at = :expires ADD runs :one",
            ConditionExpression=Attr("runs").not_exists() | Attr("runs").lt(limit),
            ExpressionAttributeValues={":one": 1, ":expires": int(time.time()) + 2 * 86_400},
        )
        return True
    except ClientError as error:
        if _is_conflict(error):
            return False
        raise
