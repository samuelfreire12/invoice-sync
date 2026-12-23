"""Runs the whole system on your computer, with AWS simulated. No account, no cost.

Usage:  python -m scripts.run_local      then open http://127.0.0.1:8000
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import boto3
from moto import mock_aws

MAX_DELIVERIES = 6


def create_resources():
    """The same table and queues that Terraform creates, inside the simulator."""
    # Fake keys, so nothing here can ever reach a real AWS account.
    for name in ("AWS_PROFILE", "AWS_SESSION_TOKEN"):
        os.environ.pop(name, None)
    os.environ.update(
        AWS_ACCESS_KEY_ID="local", AWS_SECRET_ACCESS_KEY="local", AWS_DEFAULT_REGION="us-east-1",
        AWS_EC2_METADATA_DISABLED="true",
        TABLE="invoice-sync", SECRETS_PREFIX="/invoice-sync", MAX_DELIVERIES=str(MAX_DELIVERIES),
    )
    boto3.client("dynamodb").create_table(
        TableName="invoice-sync",
        KeySchema=[{"AttributeName": "event_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "event_id", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    sqs = boto3.client("sqs")
    dead = sqs.create_queue(QueueName="invoice-sync-errors")["QueueUrl"]
    dead_arn = sqs.get_queue_attributes(QueueUrl=dead, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    redrive = json.dumps({"deadLetterTargetArn": dead_arn, "maxReceiveCount": MAX_DELIVERIES})
    queue = sqs.create_queue(
        QueueName="invoice-sync", Attributes={"RedrivePolicy": redrive, "VisibilityTimeout": "270"}
    )["QueueUrl"]
    os.environ.update(QUEUE_URL=queue, DEAD_LETTER_URL=dead)
    boto3.client("ssm").put_parameter(Name="/invoice-sync/webhook-secret", Value="local-secret", Type="SecureString")


def deliver_once(worker) -> int:
    """Do what SQS does with Lambda: deliver messages and delete the ones that worked."""
    sqs, queue = boto3.client("sqs"), os.environ["QUEUE_URL"]
    messages = sqs.receive_message(QueueUrl=queue, AttributeNames=["All"]).get("Messages", [])
    for m in messages:
        record = {
            "messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"],
            "body": m["Body"], "attributes": m["Attributes"],
        }
        if not worker.handler({"Records": [record]}, None)["batchItemFailures"]:
            sqs.delete_message(QueueUrl=queue, ReceiptHandle=m["ReceiptHandle"])
    return len(messages)


def poll(worker):
    while True:
        try:
            if not deliver_once(worker):
                time.sleep(0.3)
        except Exception as error:
            print("Worker error:", error)
            time.sleep(1)


def make_server(api, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            size = int(self.headers.get("content-length", 0))
            result = api.handler({
                "rawPath": self.path.split("?")[0],
                "requestContext": {"http": {"method": self.command}},
                "headers": {name.lower(): value for name, value in self.headers.items()},
                "body": self.rfile.read(size).decode("utf-8", "replace"),
            }, None)
            self.send_response(result["statusCode"])
            for name, value in result["headers"].items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(result["body"].encode())

        do_GET = do_POST = respond

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    port = int(os.environ.get("PORT", 8000))
    with mock_aws():
        create_resources()
        from invoice_sync import api, worker

        threading.Thread(target=poll, args=(worker,), daemon=True).start()
        server = make_server(api, port)
        print(f"Open http://127.0.0.1:{port}  (AWS and the CRM are simulated. Stop with Control + C.)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()
