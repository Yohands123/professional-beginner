import json
import re
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from pb import jobs
from pb.schema import EVENTS_PREFIX, SUPPRESSED_PREFIX, SUPPRESSED_TABLE


BUCKET = "example-events"
WORKGROUP = "example-workgroup"
TODAY = "2026-12-09"
PAST = "2026-12-01"
OTHER_PAST = "2026-12-02"


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 9, tzinfo=timezone.utc)


class DynamoDB:
    def __init__(self, *installs):
        self.installs = installs

    def get_paginator(self, name):
        assert name == "scan"
        return self

    def paginate(self, *, TableName, ProjectionExpression):
        assert TableName == "example-suppressed"
        assert ProjectionExpression == "install_id"
        return ({"Items": [{"install_id": {"S": install}}]} for install in self.installs)


class S3:
    def __init__(self, objects):
        self.objects = dict(objects)
        self.copies = []
        self.deletes = []

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, *, Bucket, Prefix):
        assert Bucket == BUCKET
        return [{"Contents": [{"Key": key} for key in self.objects if key.startswith(Prefix)]}]

    def put_object(self, *, Bucket, Key, Body, ContentType):
        assert Bucket == BUCKET
        assert ContentType == "application/json"
        self.objects[Key] = Body

    def copy_object(self, *, Bucket, Key, CopySource):
        assert Bucket == CopySource["Bucket"] == BUCKET
        self.copies.append(Key)
        self.objects[Key] = self.objects[CopySource["Key"]]

    def delete_objects(self, *, Bucket, Delete):
        assert Bucket == BUCKET
        for entry in Delete["Objects"]:
            key = entry["Key"]
            self.deletes.append(key)
            del self.objects[key]
        return {}


class Athena:
    def __init__(self, s3, partitions):
        self.s3 = s3
        self.partitions = partitions
        self.queries = []

    def start_query_execution(self, *, QueryString, WorkGroup, QueryExecutionContext):
        assert WorkGroup == WORKGROUP
        assert QueryExecutionContext == {"Database": "pb_events"}
        self.queries.append(QueryString)
        if QueryString.startswith("UNLOAD"):
            prefix = re.search(r"TO 's3://example-events/([^']+)'", QueryString)[1]
            self.s3.objects[prefix + "part.parquet"] = b"filtered rows"
        return {"QueryExecutionId": str(len(self.queries))}

    def get_query_execution(self, *, QueryExecutionId):
        return {"QueryExecution": {"Status": {"State": "SUCCEEDED"}}}

    def get_paginator(self, name):
        assert name == "get_query_results"
        return self

    def paginate(self, *, QueryExecutionId):
        query = self.queries[int(QueryExecutionId) - 1]
        assert f"dt < '{TODAY}'" in query
        assert f"install_id IN (SELECT install_id FROM pb_events.{SUPPRESSED_TABLE})" in query
        eligible = [date for date, affected in self.partitions if affected and date < TODAY]
        return [{"ResultSet": {"Rows": [
            {"Data": [{"VarCharValue": value}]} for value in ["dt", *eligible]
        ]}}]


@pytest.fixture
def job_environment(monkeypatch):
    monkeypatch.setenv("EVENTS_BUCKET", BUCKET)
    monkeypatch.setenv("ATHENA_WORKGROUP", WORKGROUP)
    monkeypatch.setenv("SUPPRESSED_TABLE", "example-suppressed")
    monkeypatch.setattr(jobs, "datetime", FrozenDateTime)


def test_purge_rewrites_only_affected_past_partitions(job_environment):
    affected = f"{EVENTS_PREFIX}dt={PAST}/"
    unaffected = f"{EVENTS_PREFIX}dt={OTHER_PAST}/original.parquet"
    current = f"{EVENTS_PREFIX}dt={TODAY}/original.parquet"
    legacy = f"events/dt={PAST}/original.json.gz"
    s3 = S3({affected + "original.parquet": b"before", unaffected: b"other",
             current: b"current", legacy: b"legacy"})
    athena = Athena(s3, [(PAST, True), (OTHER_PAST, False), (TODAY, True), ("2026-11-bad", True)])
    install_id = str(uuid4())

    assert jobs.purge_suppressed(athena=athena, s3=s3, ddb=DynamoDB(install_id)) == {"partitions": 1}

    _, unload = athena.queries
    assert f"dt = '{PAST}'" in unload
    assert f"install_id NOT IN (SELECT install_id FROM pb_events.{SUPPRESSED_TABLE})" in unload
    assert s3.copies == [affected + "purged-part.parquet"]
    assert s3.objects == {
        unaffected: b"other",
        current: b"current",
        legacy: b"legacy",
        affected + "purged-part.parquet": b"filtered rows",
        SUPPRESSED_PREFIX + "list.json": (json.dumps({"install_id": install_id}) + "\n").encode(),
    }


def test_suppression_export_keeps_markers_missing_from_snapshot(job_environment):
    covered, pending = str(uuid4()), str(uuid4())
    s3 = S3({})
    jobs.mark_suppressed(covered, s3=s3)
    jobs.mark_suppressed(pending, s3=s3)

    assert jobs.export_suppressed(ddb=DynamoDB(covered), s3=s3) == 1

    assert s3.deletes == [f"{SUPPRESSED_PREFIX}id-{covered}.json"]
    assert json.loads(s3.objects[f"{SUPPRESSED_PREFIX}id-{pending}.json"]) == {"install_id": pending}
    assert json.loads(s3.objects[f"{SUPPRESSED_PREFIX}list.json"]) == {"install_id": covered}


def test_session_export_excludes_suppressed_installs_and_omits_install_ids():
    sql = jobs.sessions_sql(f"s3://{BUCKET}/sessions/example/")
    assert f"install_id NOT IN (SELECT install_id FROM pb_events.{SUPPRESSED_TABLE})" in sql
    columns = sql.rsplit("\nSELECT\n", 1)[1].split("\nFROM dedup", 1)[0]
    assert "session_id" in columns
    assert "install_id" not in columns
