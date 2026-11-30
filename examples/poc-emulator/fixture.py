"""Minimal handler for the integration test."""

import json
import os
from urllib.parse import unquote_plus, urlsplit

import boto3
from botocore.config import Config


def handler(event, _context):
    endpoint = urlsplit(os.environ["DYNAMODB_ENDPOINT"])
    if endpoint.scheme != "https" or endpoint.hostname != "127.0.0.1" or not endpoint.port:
        raise ValueError("The integration fixture requires a loopback AWS Emulator endpoint.")
    table = boto3.client(
        "dynamodb",
        endpoint_url=endpoint.geturl(),
        region_name="us-east-1",
        verify=f"/home/emulator/.aws/emulator/{endpoint.port}/ca.pem",
        config=Config(proxies={}, connect_timeout=2, read_timeout=2),
    )
    failures = []
    for message in event["Records"]:
        for record in json.loads(message["body"]).get("Records", []):
            key = unquote_plus(record["s3"]["object"]["key"])
            if key.startswith("fail/"):
                print(f"fixture-rejected {key}", flush=True)
                failures.append({"itemIdentifier": message["messageId"]})
                break
            table.put_item(TableName=os.environ["TABLE_NAME"], Item={"pk": {"S": key}})
            print(f"fixture-stored {key}", flush=True)
    return {"batchItemFailures": failures}
