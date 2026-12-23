"""Creates the deal property that identifies each invoice in HubSpot. Run it once.

Usage:  python -m scripts.hubspot_setup      (after `python -m scripts.set_secret hubspot`)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from invoice_sync.crm import DEAL_KEY, VERSION, CrmRejected, CrmUnavailable, HubSpot
from scripts.deployment import PREFIX, outputs, session


def main():
    ssm = session(outputs()).client("ssm")
    token = ssm.get_parameter(Name=f"{PREFIX}/hubspot-token", WithDecryption=True)["Parameter"]["Value"]
    try:
        HubSpot(token).request("POST", f"/crm/properties/{VERSION}/deals", {
            "groupName": "dealinformation",
            "name": DEAL_KEY,
            "label": "Invoice number",
            "type": "string",
            "fieldType": "text",
            "hasUniqueValue": True,
        })
        print("The property was created.")
    except CrmRejected as error:
        if "409" not in str(error):
            sys.exit(str(error))
        print("The property already exists. Nothing to do.")
    except CrmUnavailable as error:
        sys.exit(f"{error} Check the key and its permissions.")


if __name__ == "__main__":
    main()
