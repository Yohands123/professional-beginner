import json
from types import SimpleNamespace
from uuid import UUID

import pytest

import handlers
from pb import agent, store


OWNER = "test-owner"
DESCRIPTION = "A small Flask application."
PLAN = {"services": [{"id": "vpc"}]}


class JobTable:
    def __init__(self):
        self.items = {}

    def put_item(self, *, Item, ConditionExpression):
        self.items[Item["pk"], Item["sk"]] = Item.copy()

    def get_item(self, *, Key, **kwargs):
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": item.copy()} if item else {}

    def update_item(self, *, Key, UpdateExpression, ConditionExpression,
                    ExpressionAttributeNames, ExpressionAttributeValues):
        item = self.items[Key["pk"], Key["sk"]]
        assert item["status"] == "running"
        for assignment in UpdateExpression.removeprefix("SET ").split(", "):
            name, value = assignment.split(" = ")
            item[ExpressionAttributeNames[name]] = ExpressionAttributeValues[value]


class QueuedWorker:
    def __init__(self, table):
        self.table = table
        self.payloads = []

    def invoke(self, *, FunctionName, InvocationType, Payload):
        assert FunctionName == "example-planner-worker"
        assert InvocationType == "Event"
        event = json.loads(Payload)
        assert self.table.items[f"USER#{event['uid']}", f"JOB#{event['job_id']}"]["stage"] == "queued"
        self.payloads.append(event)
        return {"StatusCode": 202}


@pytest.fixture
def jobs(monkeypatch):
    table = JobTable()
    worker = QueuedWorker(table)
    clock = SimpleNamespace(now=1_800_000_000)
    timer = SimpleNamespace(time=lambda: clock.now)

    def unexpected_client(*args, **kwargs):
        pytest.fail("Job tests must use fake clients")

    monkeypatch.setattr(handlers.boto3, "client", unexpected_client)
    monkeypatch.setattr(handlers, "_lambda_client", worker)
    monkeypatch.setattr(handlers, "time", timer)
    monkeypatch.setattr(store, "time", timer)
    monkeypatch.setattr(store, "table", lambda: table)
    monkeypatch.setattr(store, "take_usage", lambda uid, kind, limit: True)
    monkeypatch.setenv("WORKER_FUNCTION", "example-planner-worker")
    return table, worker, clock


def request(method, *, uid=OWNER, job_id=None, **body):
    return {
        "body": json.dumps(body),
        "pathParameters": {"job_id": job_id},
        "requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": {"sub": uid}}}},
    }


def start_job(**body):
    response = handlers.analyze(request("POST", description=DESCRIPTION, region="us-east-2", **body), None)
    assert response["statusCode"] in (200, 202)
    return json.loads(response["body"])


def read_job(job_id, uid=OWNER):
    return handlers.analyze_job(request("GET", uid=uid, job_id=job_id), None)


def test_post_creates_job_and_returns_id_before_planning(jobs, monkeypatch):
    def unexpected_planner(*args, **kwargs):
        pytest.fail("The API handler must leave planning to the queued worker")

    monkeypatch.setattr(handlers, "run_planner", unexpected_planner)
    table, worker, clock = jobs

    result = start_job()
    job_id = result["job_id"]

    assert UUID(job_id).version == 4
    assert result["status"] == "running"
    assert "plan" not in result
    assert table.items[f"USER#{OWNER}", f"JOB#{job_id}"] == {
        "pk": f"USER#{OWNER}", "sk": f"JOB#{job_id}", "status": "running", "stage": "queued",
        "created_at": clock.now, "ttl": clock.now + 24 * 3600,
    }
    [queued] = worker.payloads
    assert queued["uid"] == OWNER
    assert queued["job_id"] == job_id
    assert queued["region"] == "us-east-2"
    assert DESCRIPTION in queued["prompt"]


def test_repo_analysis_queues_before_fetching_github(jobs, monkeypatch):
    fetched = []

    class PublicRepo:
        owner = "example"
        name = "demo"

        def __init__(self, url):
            assert url == "https://github.com/example/demo"

        def branch(self):
            fetched.append("branch")
            return "main"

    monkeypatch.setattr(handlers, "Repo", PublicRepo)
    result = start_job(repo_url="https://github.com/example/demo")

    assert jobs[1].payloads[0]["job_id"] == result["job_id"]
    assert fetched == [], "GitHub I/O belongs in the worker so the API can return its ID immediately"


def test_only_the_owner_can_read_a_completed_job(jobs):
    job_id = start_job()["job_id"]
    assert store.finish_job(OWNER, job_id, plan=PLAN)

    owner = read_job(job_id)
    outsider = read_job(job_id, uid="other-user")

    assert owner["statusCode"] == 200
    assert json.loads(owner["body"]) == {"status": "done", "plan": PLAN}
    assert outsider["statusCode"] == 404
    assert "plan" not in json.loads(outsider["body"])


def test_job_expires_even_if_dynamo_has_not_removed_it(jobs):
    table, _, clock = jobs
    job_id = start_job()["job_id"]
    assert store.finish_job(OWNER, job_id, plan=PLAN)
    record = table.items[f"USER#{OWNER}", f"JOB#{job_id}"]

    clock.now = record["ttl"] - 1
    assert read_job(job_id)["statusCode"] == 200
    clock.now += 1

    assert read_job(job_id)["statusCode"] == 404
    assert (f"USER#{OWNER}", f"JOB#{job_id}") in table.items


def test_planner_failure_marks_job_failed(jobs, monkeypatch):
    def failing_planner(prompt, *, repo, region, progress):
        assert progress("writing")
        raise agent.AgentError("The planner could not finish.")

    monkeypatch.setattr(handlers, "run_planner", failing_planner)
    job_id = start_job()["job_id"]
    [queued] = jobs[1].payloads

    assert handlers.analyze_worker(queued, None) == {"ok": False}
    result = read_job(job_id)
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {"status": "failed", "error": "The planner could not finish."}
    assert jobs[0].items[f"USER#{OWNER}", f"JOB#{job_id}"]["stage"] == "failed"


def test_follow_up_fields_are_redacted_before_worker_dispatch(jobs):
    private_value = "fixture-" + "private-value"
    assignment = "password" + "=" + private_value

    result = start_job(answers={"traffic": assignment}, previous_summary=assignment)

    [queued] = jobs[1].payloads
    if private_value in queued["prompt"]:
        pytest.fail("A follow-up field reached the worker without secret redaction")
    assert "Password" in result["redacted"]
