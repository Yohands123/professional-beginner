"""Claude's tests for async /analyze, planner cost caps, left_out costs and invite-only sign-up.
(Codex's suite lives in backend/tests; this folder is excluded from the Lambda bundle.)"""
import json
import sys
import time
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import handlers  # noqa: E402
from pb import agent, store  # noqa: E402
from pb.plan import normalize_plan  # noqa: E402

PLAN = {
    "app_summary": "A Flask app.", "confidence": 0.8, "questions": [], "left_out": [],
    "services": [{"id": "ec2", "title": "App server", "why": "Flask needs compute.",
                  "status": "needed", "pillar": "performance", "est_monthly_usd": 5}],
}


# ---------------- fakes ----------------

class ConditionalCheckFailedException(Exception):
    pass


class FakeTable:
    """Just enough DynamoDB for store.py's job functions, including their conditions."""

    def __init__(self):
        self.items = {}
        self.meta = type("M", (), {"client": type("C", (), {"exceptions": type("E", (), {
            "ConditionalCheckFailedException": ConditionalCheckFailedException})})()})()

    def put_item(self, Item, ConditionExpression=None):
        key = (Item["pk"], Item["sk"])
        if ConditionExpression == "attribute_not_exists(pk)" and key in self.items:
            raise ConditionalCheckFailedException()
        self.items[key] = dict(Item)

    def get_item(self, Key, **_):
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def delete_item(self, Key):
        self.items.pop((Key["pk"], Key["sk"]), None)

    def update_item(self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeNames,
                    ExpressionAttributeValues):
        item = self.items.get((Key["pk"], Key["sk"]))
        assert ConditionExpression == "attribute_exists(pk) AND #status = :running"
        if item is None or item.get("status") != "running":
            raise ConditionalCheckFailedException()
        for part in UpdateExpression.removeprefix("SET ").split(", "):
            name, value = part.split(" = ")
            item[ExpressionAttributeNames[name]] = ExpressionAttributeValues[value]


class FakeLambda:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def invoke(self, **kw):
        if self.fail:
            raise RuntimeError("throttled")
        self.calls.append(kw)


class Bedrock:
    def __init__(self, *turns, output_tokens=100, on_call=None):
        self.turns, self.calls = list(turns), []
        self.output_tokens, self.on_call = output_tokens, on_call

    def converse(self, **request):
        self.calls.append(deepcopy(request))
        if self.on_call:
            self.on_call(len(self.calls))
        content = self.turns.pop(0) if self.turns else [{"text": "thinking out loud"}]
        return {"output": {"message": {"role": "assistant", "content": content}},
                "usage": {"outputTokens": self.output_tokens}}


def submit(plan=PLAN):
    return [{"toolUse": {"toolUseId": "s", "name": "submit_plan", "input": deepcopy(plan)}}]


def price_call(i):
    return [{"toolUse": {"toolUseId": f"p{i}", "name": "get_price", "input": {"service": "ec2", "size": "t3.micro"}}}]


@pytest.fixture
def env(monkeypatch):
    table, lam = FakeTable(), FakeLambda()
    monkeypatch.setattr(store, "table", lambda: table)
    monkeypatch.setattr(handlers, "_lambda_client", lam)
    monkeypatch.setattr(handlers.store, "take_usage", lambda *a: True)
    monkeypatch.setattr(agent.pricing, "estimate", lambda *a: {"monthly_usd": 7.5})
    monkeypatch.setenv("WORKER_FUNCTION", "worker-fn")
    monkeypatch.setenv("ANALYZER_MODEL_ID", "test-analyzer")
    return table, lam


def api(fn, uid="user-a", method="POST", body=None, job_id=None):
    event = {"requestContext": {"http": {"method": method},
                                "authorizer": {"jwt": {"claims": {"sub": uid}}}},
             "body": json.dumps(body) if body is not None else None,
             "pathParameters": {"job_id": job_id} if job_id is not None else None}
    r = fn(event, None)
    return r["statusCode"], json.loads(r["body"])


def start(description="A Flask blog with a Postgres database. password=hunter2hunter2", uid="user-a"):
    return api(handlers.analyze, uid=uid, body={"description": description, "region": "us-east-2"})


def run_worker(lam, bedrock, monkeypatch):
    monkeypatch.setattr(agent, "_bedrock", lambda: bedrock)
    payload = json.loads(lam.calls[-1]["Payload"])
    return handlers.analyze_worker(payload, None)


# ---------------- POST /analyze ----------------

def test_post_returns_job_id_at_once_and_invokes_worker_async(env):
    table, lam = env
    status, body = start()
    assert status == 200 and handlers.JOB_ID.match(body["job_id"]) and body["status"] == "running"
    assert body["redacted"] == ["Password"]  # secret removed before anything else, and the user is told
    (call,) = lam.calls
    assert call["FunctionName"] == "worker-fn" and call["InvocationType"] == "Event"
    payload = json.loads(call["Payload"])
    assert payload["uid"] == "user-a" and payload["job_id"] == body["job_id"]
    assert "hunter2hunter2" not in call["Payload"].decode()
    # The table holds status only: never the description or prompt.
    (item,) = table.items.values()
    assert item["status"] == "running" and "Flask" not in json.dumps(item, default=str)


def test_job_expires_after_24_hours(env):
    table, _ = env
    _, body = start()
    (item,) = table.items.values()
    assert item["ttl"] - item["created_at"] == 24 * 3600
    item["ttl"] = int(time.time()) - 1  # TTL deletion can lag: an expired job must already be invisible
    assert api(handlers.analyze_job, method="GET", job_id=body["job_id"])[0] == 404


def test_worker_start_failure_removes_the_job(env, monkeypatch):
    table, _ = env
    monkeypatch.setattr(handlers, "_lambda_client", FakeLambda(fail=True))
    status, body = start()
    assert status == 503 and "job_id" not in body and table.items == {}


def test_post_still_validates_input_before_creating_a_job(env):
    table, lam = env
    status, _ = api(handlers.analyze, body={"region": "us-east-2"})
    assert status == 400 and table.items == {} and lam.calls == []


# ---------------- worker + GET /analyze/{job_id} ----------------

def test_worker_stores_plan_and_owner_reads_it(env, monkeypatch):
    table, lam = env
    _, body = start()
    job = body["job_id"]
    assert api(handlers.analyze_job, method="GET", job_id=job)[1] == {"status": "running", "stage": "queued"}

    assert run_worker(lam, Bedrock(price_call(1), submit()), monkeypatch) == {"ok": True}
    status, out = api(handlers.analyze_job, method="GET", job_id=job)
    assert status == 200 and out["status"] == "done"
    assert [s["id"] for s in out["plan"]["services"]] == ["ec2", "budget"]
    assert out["plan"]["services"][0]["params"]  # guided params resolved like before


def test_only_the_owner_can_read_or_cancel_a_job(env, monkeypatch):
    table, lam = env
    _, body = start(uid="user-a")
    run_worker(lam, Bedrock(submit()), monkeypatch)
    assert api(handlers.analyze_job, uid="user-b", method="GET", job_id=body["job_id"])[0] == 404
    api(handlers.analyze_job, uid="user-b", method="DELETE", job_id=body["job_id"])
    assert api(handlers.analyze_job, uid="user-a", method="GET", job_id=body["job_id"])[1]["status"] == "done"


def test_stage_shows_what_the_planner_is_doing(env, monkeypatch):
    table, lam = env
    _, body = start()
    seen = []

    def peek(_n):
        seen.append(api(handlers.analyze_job, method="GET", job_id=body["job_id"])[1]["stage"])

    run_worker(lam, Bedrock(price_call(1), submit(), on_call=peek), monkeypatch)
    assert seen == ["thinking", "checking_prices"]


def test_cancel_stops_the_worker_before_the_next_model_call(env, monkeypatch):
    table, lam = env
    _, body = start()

    def cancel_after_first(n):
        if n == 1:
            assert api(handlers.analyze_job, method="DELETE", job_id=body["job_id"]) == (200, {"cancelled": True})

    bedrock = Bedrock(price_call(1), price_call(2), submit(), on_call=cancel_after_first)
    assert run_worker(lam, bedrock, monkeypatch) == {"cancelled": True}
    assert len(bedrock.calls) == 1  # no tokens spent after cancel
    assert table.items == {}  # nothing was written back


def test_cancelled_before_start_never_calls_the_model(env, monkeypatch):
    table, lam = env
    _, body = start()
    api(handlers.analyze_job, method="DELETE", job_id=body["job_id"])
    bedrock = Bedrock(submit())
    assert run_worker(lam, bedrock, monkeypatch) == {"cancelled": True}
    assert bedrock.calls == []


def test_planner_failure_is_reported_as_failed(env, monkeypatch):
    table, lam = env
    _, body = start()
    run_worker(lam, Bedrock(output_tokens=10), monkeypatch)  # never submits
    out = api(handlers.analyze_job, method="GET", job_id=body["job_id"])[1]
    assert out["status"] == "failed" and "didn't finish" in out["error"]


def test_unexpected_worker_error_is_generic(env, monkeypatch, capsys):
    table, lam = env
    _, body = start()

    class Boom:
        def converse(self, **_):
            raise ValueError("secret detail from the request")

    run_worker(lam, Boom(), monkeypatch)
    out = api(handlers.analyze_job, method="GET", job_id=body["job_id"])[1]
    assert out == {"status": "failed", "error": "Something went wrong while planning. Try again."}
    assert "secret detail" not in capsys.readouterr().out


def test_dead_worker_shows_as_failed(env):
    table, _ = env
    _, body = start()
    (item,) = table.items.values()
    item["created_at"] -= handlers.JOB_STALE_SECONDS + 1
    out = api(handlers.analyze_job, method="GET", job_id=body["job_id"])[1]
    assert out["status"] == "failed"


@pytest.mark.parametrize("job_id", ["", "../PROFILE", "PROJECT#x", "00000000-0000-1000-8000-000000000000"])
def test_bad_job_ids_are_rejected(env, job_id):
    assert api(handlers.analyze_job, method="GET", job_id=job_id)[0] == 400


def test_worker_ignores_malformed_payloads(env):
    assert handlers.analyze_worker({"uid": "", "job_id": "x"}, None) == {"ok": False}


# ---------------- planner cost caps ----------------

def test_every_call_caps_max_tokens_and_turns_are_capped(monkeypatch):
    monkeypatch.setattr(agent.pricing, "estimate", lambda *a: {"monthly_usd": 1})
    bedrock = Bedrock(*[price_call(i) for i in range(50)], output_tokens=10)
    with pytest.raises(agent.AgentError):
        agent.run_planner("plan this", client=bedrock, model_id="m")
    assert len(bedrock.calls) == agent.MAX_TURNS
    assert all(c["inferenceConfig"]["maxTokens"] == agent.MAX_TOKENS_PER_TURN for c in bedrock.calls)
    assert agent.MAX_TOKENS_PER_TURN <= 3000 and agent.MAX_TURNS <= 8
    # Near the end, the model is told to submit.
    assert "submit_plan" in json.dumps(bedrock.calls[-1]["messages"][-1])


def test_total_output_tokens_are_capped(monkeypatch):
    monkeypatch.setattr(agent.pricing, "estimate", lambda *a: {"monthly_usd": 1})
    bedrock = Bedrock(*[price_call(i) for i in range(50)], output_tokens=agent.MAX_TOKENS_PER_TURN)
    with pytest.raises(agent.AgentError):
        agent.run_planner("plan this", client=bedrock, model_id="m")
    assert len(bedrock.calls) * agent.MAX_TOKENS_PER_TURN <= agent.MAX_OUTPUT_TOKENS


def test_submit_on_the_budget_limit_still_counts(monkeypatch):
    bedrock = Bedrock(submit(), output_tokens=agent.MAX_OUTPUT_TOKENS)
    assert agent.run_planner("plan this", client=bedrock, model_id="m")["services"][0]["id"] == "ec2"


# ---------------- planner prompt + left_out costs ----------------

def test_prompt_prefers_the_guided_catalog_and_offers_cheaper_options_as_left_out():
    s = agent.SYSTEM
    assert "Prefer services in the guided catalog" in s and "spotlight" in s
    assert "Lightsail" in s and "left_out" in s and "cost_note" in s and "final say" in s


def test_left_out_keeps_cost_and_difference():
    plan = normalize_plan({**PLAN, "left_out": [
        {"title": "Lightsail", "why": "One small box fits.", "est_monthly_usd": 7, "cost_note": "about $9/month less"},
        {"title": "NAT gateway", "why": "Not needed.", "est_monthly_usd": True, "cost_note": 5},
        {"title": "X", "why": "y", "est_monthly_usd": -3}]})
    assert plan["left_out"][0] == {"title": "Lightsail", "why": "One small box fits.", "est_monthly_usd": 7.0,
                                   "cost_note": "about $9/month less"}
    assert plan["left_out"][1] == {"title": "NAT gateway", "why": "Not needed."}
    assert plan["left_out"][2] == {"title": "X", "why": "y"}


# ---------------- stack: worker, routes, invite-only ----------------

@pytest.fixture(scope="module")
def template(tmp_path_factory):
    from aws_cdk import App
    from aws_cdk.assertions import Template
    backend = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(backend))
    from stacks.pb_stack import ProfessionalBeginnerStack
    with pytest.MonkeyPatch.context() as m:
        m.chdir(backend)
        app = App(outdir=str(tmp_path_factory.mktemp("synth")))
        stack = ProfessionalBeginnerStack(app, "AsyncTest", extension_id="a" * 32, auth_domain_prefix="pb-async-test",
                                          analyzer_model_id="us.amazon.test-analyzer", writer_model_id="test-writer",
                                          alert_email="alerts@example.invalid", monthly_budget_usd=20)
        return Template.from_stack(stack).to_json()


def _fn(t, handler):
    return next((k, r["Properties"]) for k, r in t["Resources"].items()
                if r["Type"] == "AWS::Lambda::Function" and r["Properties"].get("Handler") == handler)


def _actions(t, fn_props):
    role = fn_props["Role"]["Fn::GetAtt"][0]
    out = set()
    for r in t["Resources"].values():
        if r["Type"] == "AWS::IAM::Policy" and {"Ref": role} in r["Properties"].get("Roles", []):
            for st in r["Properties"]["PolicyDocument"]["Statement"]:
                a = st["Action"]
                out |= set(a if isinstance(a, list) else [a])
    return out


def test_self_sign_up_is_off(template):
    (pool,) = [r for r in template["Resources"].values() if r["Type"] == "AWS::Cognito::UserPool"]
    assert pool["Properties"]["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"] is True


def test_worker_is_async_only_with_5_minute_timeout_and_no_retries(template):
    wid, worker = _fn(template, "handlers.analyze_worker")
    assert worker["Timeout"] == 300
    (cfg,) = [r["Properties"] for r in template["Resources"].values()
              if r["Type"] == "AWS::Lambda::EventInvokeConfig"]
    assert cfg["MaximumRetryAttempts"] == 0
    # Not reachable from the API: no integration points at it.
    for r in template["Resources"].values():
        if r["Type"] == "AWS::ApiGatewayV2::Integration":
            assert wid not in json.dumps(r["Properties"])


def test_only_the_worker_calls_the_planner_model(template):
    _, post = _fn(template, "handlers.analyze")
    _, worker = _fn(template, "handlers.analyze_worker")
    _, job = _fn(template, "handlers.analyze_job")
    assert "bedrock:InvokeModel" in _actions(template, worker)
    assert "bedrock:InvokeModel" not in _actions(template, post) | _actions(template, job)
    assert "lambda:InvokeFunction" in _actions(template, post)
    assert _actions(template, job) == {"dynamodb:GetItem", "dynamodb:DeleteItem"}


def test_job_routes_require_sign_in(template):
    routes = {r["Properties"]["RouteKey"]: r["Properties"] for r in template["Resources"].values()
              if r["Type"] == "AWS::ApiGatewayV2::Route"}
    for key in ("POST /analyze", "GET /analyze/{job_id}", "DELETE /analyze/{job_id}"):
        assert routes[key].get("AuthorizationType") == "JWT", key
