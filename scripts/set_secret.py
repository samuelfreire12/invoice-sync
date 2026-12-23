"""Stores secrets in AWS, encrypted. They never touch a file or the Terraform state.

Usage:  python -m scripts.set_secret webhook     create a random webhook secret
        python -m scripts.set_secret hubspot     paste a HubSpot service key (it is not shown)

A running function can take up to 5 minutes to see a new value.
"""

import getpass
import secrets
import sys

from scripts.deployment import PREFIX, outputs, session


def main():
    if sys.argv[1:] == ["webhook"]:
        name, value = "webhook-secret", secrets.token_urlsafe(32)
    elif sys.argv[1:] == ["hubspot"]:
        name, value = "hubspot-token", getpass.getpass("HubSpot service key: ").strip()
        if not value:
            sys.exit("Nothing was pasted, so nothing changed.")
    else:
        sys.exit(__doc__)
    ssm = session(outputs()).client("ssm")
    ssm.put_parameter(Name=f"{PREFIX}/{name}", Value=value, Type="SecureString", Overwrite=True)
    print(f"{PREFIX}/{name} saved.")


if __name__ == "__main__":
    main()
