"""DynamoDB single-table access.

pk = USER#<sub>
  sk = PROFILE              mode, telemetry consent, connection (role ARN + external id)
  sk = PROJECT#<id>         saved plan + completed steps (only when the user chose Save)
pk = USAGE#<sub>#<date>     request counter with TTL

Nothing secret is ever stored: no keys, no passwords, no repo contents.
"""
import os
import time
from datetime import datetime, timedelta, timezone

import boto3
from boto3.dynamodb.conditions import Key

_table = None


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _table


def get_profile(uid: str) -> dict:
    return table().get_item(Key={"pk": f"USER#{uid}", "sk": "PROFILE"}).get("Item") or {}


def update_profile(uid: str, **fields) -> None:
    if not fields:
        return
    names = {f"#{k}": k for k in fields}
    values = {f":{k}": v for k, v in fields.items()}
    expr = "SET " + ", ".join(f"#{k} = :{k}" for k in fields)
    table().update_item(Key={"pk": f"USER#{uid}", "sk": "PROFILE"},
                        UpdateExpression=expr, ExpressionAttributeNames=names, ExpressionAttributeValues=values)


def put_project(uid: str, project_id: str, data: dict) -> None:
    table().put_item(Item={"pk": f"USER#{uid}", "sk": f"PROJECT#{project_id}",
                           "updated_at": datetime.now(timezone.utc).isoformat(), **data})


def list_projects(uid: str) -> list[dict]:
    items = table().query(KeyConditionExpression=Key("pk").eq(f"USER#{uid}") & Key("sk").begins_with("PROJECT#"))["Items"]
    return [{"id": i["sk"].split("#", 1)[1], "title": i.get("title", ""), "updated_at": i.get("updated_at"),
             "done": len(i.get("completed", [])), "total": len(i.get("plan", {}).get("services", []))} for i in items]


def get_project(uid: str, project_id: str) -> dict | None:
    return table().get_item(Key={"pk": f"USER#{uid}", "sk": f"PROJECT#{project_id}"}).get("Item")


def delete_project(uid: str, project_id: str) -> None:
    table().delete_item(Key={"pk": f"USER#{uid}", "sk": f"PROJECT#{project_id}"})


def delete_everything(uid: str) -> int:
    t = table()
    items = t.query(KeyConditionExpression=Key("pk").eq(f"USER#{uid}"))["Items"]
    keys = [{"pk": i["pk"], "sk": i["sk"]} for i in items]
    # Request counters live under USAGE#<sub>#<day> and expire after 3 days; delete the live ones too.
    today = datetime.now(timezone.utc)
    for d in range(4):
        day = (today - timedelta(days=d)).strftime("%Y-%m-%d")
        keys += [{"pk": f"USAGE#{uid}#{day}", "sk": kind} for kind in ("analyze", "explain", "verify")]
    with t.batch_writer() as b:
        for k in keys:
            b.delete_item(Key=k)
    return len(items)


_suppressed = None


def suppressed_table():
    global _suppressed
    if _suppressed is None:
        _suppressed = boto3.resource("dynamodb").Table(os.environ["SUPPRESSED_TABLE"])
    return _suppressed


def suppress_install(install_id: str) -> None:
    """'Delete my usage data': training excludes this ID from now on; a monthly job purges it from S3."""
    suppressed_table().put_item(Item={"install_id": install_id,
                                      "suppressed_at": datetime.now(timezone.utc).strftime("%Y-%m-%d")})


def is_suppressed(install_id: str) -> bool:
    return "Item" in suppressed_table().get_item(Key={"install_id": install_id}, ProjectionExpression="install_id")


def take_usage(uid: str, kind: str, limit: int) -> bool:
    """Atomically count one request; False once today's limit is reached."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        table().update_item(
            Key={"pk": f"USAGE#{uid}#{day}", "sk": kind},
            UpdateExpression="ADD #n :one SET #ttl = :ttl",
            ConditionExpression="attribute_not_exists(#n) OR #n < :limit",
            ExpressionAttributeNames={"#n": "count", "#ttl": "ttl"},
            ExpressionAttributeValues={":one": 1, ":limit": limit, ":ttl": int(time.time()) + 3 * 86400},
        )
        return True
    except table().meta.client.exceptions.ConditionalCheckFailedException:
        return False
