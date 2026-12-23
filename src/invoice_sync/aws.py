"""AWS clients and settings shared by both functions."""

import os
import time
from functools import cache

import boto3
from botocore.exceptions import ClientError

SECRET_TTL_SECONDS = 300
_secrets: dict[str, tuple[float, str | None]] = {}


@cache
def client(name: str):
    return boto3.client(name)


def setting(name: str) -> str:
    return os.environ[name]


def secret(name: str) -> str | None:
    """Read a secret from Parameter Store, or None if it was never set. Cached for 5 minutes."""
    cached = _secrets.get(name)
    if cached and cached[0] > time.time():
        return cached[1]
    try:
        response = client("ssm").get_parameter(Name=f"{setting('SECRETS_PREFIX')}/{name}", WithDecryption=True)
        value = response["Parameter"]["Value"]
    except ClientError as error:
        if error.response["Error"]["Code"] != "ParameterNotFound":
            raise
        value = None
    _secrets[name] = (time.time() + SECRET_TTL_SECONDS, value)
    return value
