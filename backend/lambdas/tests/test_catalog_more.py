"""Guided catalog coverage: every check runs only calls the read-only role allows, never ones it denies."""
import re
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pb import checks  # noqa: E402
from pb.catalog import CATALOG, public_catalog, resolve_params  # noqa: E402
from pb.checks import REGISTRY, run_checks  # noqa: E402
from pb.catalog_more import MORE  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
IAM_PREFIX = {"apigatewayv2": "apigateway", "elbv2": "elasticloadbalancing"}


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _role_actions():
    doc = yaml.load((ROOT / "onboarding" / "connect-readonly-role.yaml").read_text(encoding="utf-8"), Loader=_Loader)
    allow, deny = set(), set()
    for st in doc["Resources"]["ReadOnlyRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]:
        acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
        (allow if st["Effect"] == "Allow" else deny).update(acts)
    return allow, deny


class Resp(dict):
    """Any key -> empty Resp; iterates as empty. Lets each check run its first-path calls."""
    def __getitem__(self, k):
        return Resp()

    def __iter__(self):
        return iter(())


class Recorder:
    def __init__(self):
        self.calls = set()

    def __call__(self, service, region=None):
        rec = self

        class Client:
            def __getattr__(self, method):
                if method == "get_paginator":
                    def pag(op):
                        rec.calls.add((service, op))
                        return type("P", (), {"paginate": lambda self, **kw: [Resp()]})()
                    return pag

                def call(**kw):
                    rec.calls.add((service, method))
                    return Resp()
                return call
        return Client()


# boto3 method -> IAM action where the names differ
ALIAS = {("s3", "list_buckets"): "s3:ListAllMyBuckets", ("budgets", "describe_budgets"): "budgets:ViewBudget",
         ("rds", "describe_db_instances"): "rds:DescribeDBInstances"}


def _iam(service, method):
    if service == "apigatewayv2":
        return "apigateway:GET"
    if (service, method) in ALIAS:
        return ALIAS[(service, method)]
    return f"{IAM_PREFIX.get(service, service)}:{''.join(w.title() for w in method.split('_'))}"


@pytest.mark.parametrize("sid", sorted(CATALOG))
def test_every_check_call_is_allowed_by_the_role_and_none_denied(sid):
    allow, deny = _role_actions()
    rec = Recorder()
    entry = CATALOG[sid]
    run_checks(rec, entry["checks"], resolve_params(sid, {}))
    for service, method in rec.calls:
        if service == "sts":
            continue  # caller identity needs no permission
        action = _iam(service, method)
        assert action in allow, f"{sid}: role lacks {action}"
        assert action not in deny, f"{sid}: {action} is denied"


def test_lambda_checks_never_read_environment_variables():
    rec = Recorder()
    run_checks(rec, CATALOG["lambda"]["checks"], resolve_params("lambda", {}))
    assert {m for s, m in rec.calls if s == "lambda"} <= {"get_function_concurrency", "get_function_url_config"}
    _, deny = _role_actions()
    assert {"lambda:GetFunctionConfiguration", "lambda:ListFunctions", "lambda:GetFunction"} <= deny


def test_apigateway_read_is_scoped_to_http_apis_not_api_keys():
    text = (ROOT / "onboarding" / "connect-readonly-role.yaml").read_text(encoding="utf-8")
    block = text.split("DescribeHttpApisOnly", 1)[1].split("- Sid:", 1)[0]
    assert "arn:aws:apigateway:*::/apis" in block and "apikeys" not in block.replace("Not /apikeys", "")


def test_bundled_template_matches_onboarding():
    a = (ROOT / "onboarding" / "connect-readonly-role.yaml").read_bytes().replace(b"\r\n", b"\n")
    b = (ROOT / "extension" / "sidepanel" / "connect-readonly-role.yaml").read_bytes().replace(b"\r\n", b"\n")
    assert a == b


@pytest.mark.parametrize("sid", sorted(MORE))
def test_new_entries_are_complete(sid):
    e = CATALOG[sid]
    assert e["console"].startswith("https://") and ".console.aws.amazon.com/" in e["console"]
    re.compile(e["url_match"])
    assert e["checks"] and all(c["name"] in REGISTRY for c in e["checks"])
    assert any(c["level"] == "required" for c in e["checks"])
    params = set(e["defaults"]) | {"region"}
    for sub in e["substeps"]:
        assert sub["beginner"] and sub["pro"] and (sub["target"].get("text") or sub["target"].get("label"))
        for text in (sub["beginner"], sub["pro"], sub.get("hint", ""), e["console"]):
            assert set(re.findall(r"\{(\w+)\}", text)) <= params, f"{sid}.{sub['id']}: unknown placeholder"
    assert sid in public_catalog()


def test_secret_and_identity_pages_are_spotlight_only():
    for sid in ("secrets_manager", "iam_role", "acm_certificate"):
        assert not any(sub.get("fill") for sub in CATALOG[sid]["substeps"]), sid


def test_buying_a_domain_is_left_to_the_user():
    hint = {s["id"]: s for s in CATALOG["route53"]["substeps"]}["zone"]["hint"]
    assert "payment" in hint.lower()


# ---------- behaviour of a few new checks with realistic responses ----------

class _CE(checks.ClientError):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


def _clients(**svcs):
    return lambda name, region=None: svcs[name]


def test_lambda_url_open_is_flagged():
    class L:
        def get_function_url_config(self, **kw):
            return {"AuthType": "NONE"}
    r = REGISTRY["lambda_url_not_open"](_clients(**{"lambda": L()}), {"name": "fn"})
    assert r.ok is False and r.level == "advice"


def test_lambda_missing_function():
    class L:
        def get_function_concurrency(self, **kw):
            raise _CE("ResourceNotFoundException")
    assert REGISTRY["lambda_exists"](_clients(**{"lambda": L()}), {"name": "fn"}).ok is False


def test_iam_admin_role_fails():
    class I:
        def list_attached_role_policies(self, **kw):
            return {"AttachedPolicies": [{"PolicyName": "AdministratorAccess"}]}
    assert REGISTRY["iam_role_not_admin"](_clients(iam=I()), {"name": "r"}).ok is False


def test_sns_subscriber_count_never_returns_endpoints():
    class S:
        def get_paginator(self, op):
            return type("P", (), {"paginate": lambda self: [{"Topics": [{"TopicArn": "arn:aws:sns:x:1:alerts"}]}]})()

        def list_subscriptions_by_topic(self, **kw):
            return {"Subscriptions": [{"SubscriptionArn": "arn:aws:sns:x:1:alerts:abc", "Endpoint": "me@example.com"}]}
    r = REGISTRY["sns_has_subscriber"](_clients(sns=S()), {"name": "alerts"})
    assert r.ok is True and "example.com" not in str(r.to_dict())


def test_acm_region_param_is_validated():
    seen = {}

    class A:
        def list_certificates(self, **kw):
            return {"CertificateSummaryList": [{"DomainName": "site.dev", "Status": "ISSUED"}]}

    def clients(name, region=None):
        seen["region"] = region
        return A()
    assert REGISTRY["acm_cert_issued"](clients, {"domain": "site.dev", "cert_region": "evil/../x"}).ok is True
    assert seen["region"] == "us-east-1"
