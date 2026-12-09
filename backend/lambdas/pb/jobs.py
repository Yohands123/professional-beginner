"""Scheduled data jobs for the anonymous usage events (EventBridge -> Lambda -> Athena).

daily    build_sessions(): export the suppression list, then rebuild pb_events.sessions
         (one row per session, no install_id) with an Athena CTAS.
monthly  purge_suppressed(): rewrite every past dt= partition that holds rows from a
         suppressed install, without those rows (UNLOAD kept rows -> swap files).

"Delete my usage data" puts the install ID in the suppression table at once; training
queries exclude it from then on, and this monthly job removes it from S3.
"""
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone

import boto3

from .schema import (DATABASE, EVENT_COLUMNS, EVENTS_PREFIX, EVENTS_TABLE, SESSIONS_TABLE, SUPPRESSED_PREFIX,
                     SUPPRESSED_TABLE)

DT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class JobError(RuntimeError):
    pass


def _env():
    return os.environ["EVENTS_BUCKET"], os.environ["ATHENA_WORKGROUP"]


# ---------------- Athena helper ----------------

def run_query(sql: str, athena=None, max_wait_s: int = 600) -> str:
    athena = athena or boto3.client("athena")
    _, workgroup = _env()
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=workgroup,
                                       QueryExecutionContext={"Database": DATABASE})["QueryExecutionId"]
    waited, delay = 0.0, 0.5
    while waited < max_wait_s:
        state = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if state["State"] == "SUCCEEDED":
            return qid
        if state["State"] in ("FAILED", "CANCELLED"):
            raise JobError(f"Athena query {state['State'].lower()}: {state.get('StateChangeReason', '')[:200]}")
        time.sleep(delay)
        waited += delay
        delay = min(delay * 2, 5)
    athena.stop_query_execution(QueryExecutionId=qid)
    raise JobError("Athena query timed out")


def query_column(sql: str, athena=None) -> list[str]:
    athena = athena or boto3.client("athena")
    qid = run_query(sql, athena)
    out = []
    for page in athena.get_paginator("get_query_results").paginate(QueryExecutionId=qid):
        for row in page["ResultSet"]["Rows"]:
            out.append(row["Data"][0].get("VarCharValue", ""))
    return out[1:]  # first row is the header


# ---------------- S3 helpers ----------------

def _keys(s3, bucket: str, prefix: str) -> list[str]:
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys += [o["Key"] for o in page.get("Contents", [])]
    return keys


def _delete(s3, bucket: str, keys: list[str]) -> None:
    for i in range(0, len(keys), 1000):
        s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]], "Quiet": True})


# ---------------- suppression list ----------------

def mark_suppressed(install_id: str, s3=None) -> None:
    """Visible to Athena at once (pb_events.suppressed_installs reads every file under suppressed/),
    so the API only says "excluded" after training queries can see it."""
    s3 = s3 or boto3.client("s3")
    bucket, _ = _env()
    s3.put_object(Bucket=bucket, Key=f"{SUPPRESSED_PREFIX}id-{install_id}.json",
                  Body=(json.dumps({"install_id": install_id}) + "\n").encode(), ContentType="application/json")


def export_suppressed(ddb=None, s3=None) -> int:
    """DynamoDB suppression table -> s3://<bucket>/suppressed/list.json (JSON lines) for Athena.
    Per-ID marker files already covered by the new list are then removed (never ones it doesn't cover)."""
    ddb = ddb or boto3.client("dynamodb")
    s3 = s3 or boto3.client("s3")
    bucket, _ = _env()
    ids = []
    for page in ddb.get_paginator("scan").paginate(TableName=os.environ["SUPPRESSED_TABLE"],
                                                    ProjectionExpression="install_id"):
        ids += [i["install_id"]["S"] for i in page.get("Items", [])]
    body = "".join(json.dumps({"install_id": i}) + "\n" for i in sorted(set(ids)))
    s3.put_object(Bucket=bucket, Key=f"{SUPPRESSED_PREFIX}list.json", Body=body.encode(), ContentType="application/json")
    covered = {f"{SUPPRESSED_PREFIX}id-{i}.json" for i in ids}
    _delete(s3, bucket, [k for k in _keys(s3, bucket, SUPPRESSED_PREFIX) if k in covered])
    return len(ids)


# ---------------- daily: sessions table ----------------

def sessions_sql(location: str) -> str:
    return f"""
CREATE TABLE {DATABASE}.{SESSIONS_TABLE}
WITH (format = 'PARQUET', write_compression = 'SNAPPY', external_location = '{location}') AS
WITH raw AS (
  SELECT * FROM {DATABASE}.{EVENTS_TABLE}
  WHERE dt >= date_format(current_date - interval '365' day, '%Y-%m-%d')
    AND schema_version >= 2 AND event_id IS NOT NULL AND session_id IS NOT NULL
    AND install_id NOT IN (SELECT install_id FROM {DATABASE}.{SUPPRESSED_TABLE})
),
dedup AS (
  SELECT * FROM (SELECT raw.*, row_number() OVER (PARTITION BY event_id ORDER BY ts) AS rn FROM raw) WHERE rn = 1
)
SELECT
  session_id,
  min(dt) AS first_dt,
  max(ts) AS last_ts,
  max_by(mode, ts) FILTER (WHERE mode IS NOT NULL) AS mode,
  max_by(region, ts) FILTER (WHERE region IS NOT NULL) AS region,
  max_by(app_tags, ts) FILTER (WHERE cardinality(app_tags) > 0) AS app_tags,
  max_by(plan_services, ts) FILTER (WHERE type = 'plan_shown') AS plan_services,
  max_by(final_services, ts) FILTER (WHERE type = 'session_end') AS final_services,
  map_agg(question_id, answer_value) FILTER (WHERE type = 'question_answered'
    AND question_id IS NOT NULL AND answer_value IS NOT NULL) AS answers,
  count_if(type = 'step_done') AS steps_done,
  count_if(type = 'step_skipped') AS steps_skipped,
  count_if(type = 'keep_anyway') AS keep_anyway,
  count_if(type = 'check_result' AND check_ok = false) AS checks_failed,
  count_if(type = 'explain_clicked') AS explains,
  count_if(type = 'plan_edited') AS plan_edits,
  bool_or(type = 'session_end') AS completed
FROM dedup
GROUP BY session_id
"""


def build_sessions(athena=None, s3=None, ddb=None) -> dict:
    s3 = s3 or boto3.client("s3")
    bucket, _ = _env()
    export_suppressed(ddb, s3)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    location = f"s3://{bucket}/sessions/run={run_id}/"
    run_query(f"DROP TABLE IF EXISTS {DATABASE}.{SESSIONS_TABLE}", athena)
    run_query(sessions_sql(location), athena)
    # The table now points at the new run; remove older runs.
    old = [k for k in _keys(s3, bucket, "sessions/") if not k.startswith(f"sessions/run={run_id}/")]
    _delete(s3, bucket, old)
    return {"run": run_id, "removed_old_objects": len(old)}


# ---------------- monthly: purge suppressed installs ----------------

def purge_suppressed(athena=None, s3=None, ddb=None) -> dict:
    s3 = s3 or boto3.client("s3")
    bucket, _ = _env()
    if export_suppressed(ddb, s3) == 0:
        return {"partitions": 0}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")  # today's partition is still being written
    dts = [d for d in query_column(
        f"SELECT DISTINCT dt FROM {DATABASE}.{EVENTS_TABLE} "
        f"WHERE dt < '{today}' AND install_id IN (SELECT install_id FROM {DATABASE}.{SUPPRESSED_TABLE})", athena)
        if DT.match(d)]
    cols = ", ".join(c for c, _ in EVENT_COLUMNS)
    for dt in dts:
        staging = f"staging/{uuid.uuid4()}/"
        run_query(
            f"UNLOAD (SELECT {cols} FROM {DATABASE}.{EVENTS_TABLE} WHERE dt = '{dt}' "
            f"AND install_id NOT IN (SELECT install_id FROM {DATABASE}.{SUPPRESSED_TABLE})) "
            f"TO 's3://{bucket}/{staging}' WITH (format = 'PARQUET', compression = 'SNAPPY')", athena)
        old = _keys(s3, bucket, f"{EVENTS_PREFIX}dt={dt}/")
        new = _keys(s3, bucket, staging)
        for k in new:
            s3.copy_object(Bucket=bucket, Key=f"{EVENTS_PREFIX}dt={dt}/purged-{k.rsplit('/', 1)[-1]}",
                           CopySource={"Bucket": bucket, "Key": k})
        _delete(s3, bucket, old + new)
    return {"partitions": len(dts)}
