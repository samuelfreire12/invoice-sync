"""Reads what Terraform created and opens a session in that account, never in another one."""

import json
import subprocess
import sys
from pathlib import Path

import boto3

INFRA = Path(__file__).parent.parent / "infra"
PREFIX = "/invoice-sync"


def outputs() -> dict[str, str]:
    result = subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True)
    values = {name: item["value"] for name, item in json.loads(result.stdout or "{}").items()}
    if "account_id" not in values:
        sys.exit("The project is not deployed yet. Run `terraform apply` in the infra folder first.")
    return values


def session(deployed: dict[str, str]) -> boto3.Session:
    opened = boto3.Session(profile_name=deployed["profile"], region_name=deployed["region"])
    account = opened.client("sts").get_caller_identity()["Account"]
    if account != deployed["account_id"]:
        sys.exit(f"Stopped: these credentials belong to account {account}, not to {deployed['account_id']}.")
    return opened
