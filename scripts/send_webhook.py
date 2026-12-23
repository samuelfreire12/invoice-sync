"""Sends a signed webhook, like a billing system would.

Usage:  python -m scripts.send_webhook evt-1001
        Run it twice with the same id to see the duplicate being ignored.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from invoice_sync.demo import build_invoice
from invoice_sync.security import sign
from scripts.deployment import PREFIX, outputs, session


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    deployed = outputs()
    ssm = session(deployed).client("ssm")
    secret = ssm.get_parameter(Name=f"{PREFIX}/webhook-secret", WithDecryption=True)["Parameter"]["Value"]

    body = json.dumps({"id": sys.argv[1], "document": build_invoice(2001)})
    timestamp = str(int(time.time()))
    request = urllib.request.Request(deployed["webhook_url"], data=body.encode(), headers={
        "content-type": "application/json",
        "x-webhook-timestamp": timestamp,
        "x-webhook-signature": sign(secret, timestamp, body),
    })
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            print(response.status, response.read().decode())
    except urllib.error.HTTPError as error:
        print(error.code, error.read().decode())


if __name__ == "__main__":
    main()
