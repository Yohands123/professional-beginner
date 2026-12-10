"""Lambda entry points. Each API route maps to one function here.

Privacy rules enforced in this file:
- no AWS keys are ever accepted; account access is a read-only role
- free text is secret-scanned before it reaches the model or storage
- projects are stored only when the user explicitly chooses Save
- request bodies are never logged
"""
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

import boto3

from pb import store
from pb.agent import run_planner, write_card, wrap, AgentError, Cancelled
from pb.catalog import CATALOG, resolve_params, public_catalog
from pb.checks import run_checks, summarize, cloudtrail_seen
from pb.github import Repo, RepoError
from pb.http import handler_wrapper, body, user_id, user_name, HttpError
from pb.redact import redact
from pb import jobs
from pb.telemetry import clean_batch, uuid4

REGIONS = {"ca-central-1", "us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ap-south-1"}
ROLE_ARN = re.compile(r"^arn:aws:iam::(\d{12}):role/(ProfessionalBeginnerReadOnly[\w+=,.@-]{0,40})$")
LIMITS = {"analyze": int(os.environ.get("LIMIT_ANALYZE", 20)),
          "explain": int(os.environ.get("LIMIT_EXPLAIN", 100)),
          "verify": int(os.environ.get("LIMIT_VERIFY", 1500))}


def _region(v):
    return v if v in REGIONS else "ca-central-1"


def _limit(uid, kind):
    if not store.take_usage(uid, kind, LIMITS[kind]):
        raise HttpError(429, "You've hit today's limit for this. It resets at midnight UTC.")


# ---------------- planning (async: POST starts a job, a worker runs it, GET polls it) ----------------

JOB_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
JOB_STALE_SECONDS = 330  # worker timeout (300 s) plus a margin: a job still "running" after this has died
_lambda_client = None


def _start_worker(payload: dict) -> None:
    global _lambda_client
    _lambda_client = _lambda_client or boto3.client("lambda")
    _lambda_client.invoke(FunctionName=os.environ["WORKER_FUNCTION"], InvocationType="Event",
                          Payload=json.dumps(payload).encode())


@handler_wrapper
def analyze(event, _ctx):
    """POST /analyze: validate, then hand the slow model work to the worker. Returns {job_id} at once."""
    uid = user_id(event)
    data = body(event)
    _limit(uid, "analyze")
    region = _region(data.get("region"))

    description, found_desc = redact(str(data.get("description", ""))[:4000])
    found = list(found_desc)
    answers = {}
    if isinstance(data.get("answers"), dict):
        for k, v in list(data["answers"].items())[:12]:
            (key, f1), (val, f2) = redact(str(k)[:40]), redact(str(v)[:40])
            answers[key] = val
            found += f1 + f2
    prev, f3 = redact(str(data.get("previous_summary", ""))[:500])
    found += f3
    repo = None
    if data.get("repo_url"):
        try:
            repo = Repo(str(data["repo_url"]))  # URL checked locally; GitHub is only contacted by the worker
        except RepoError as e:
            raise HttpError(400, str(e))

    parts = [f"Region: {region}."]
    if repo:
        parts.append(f"Public repo: github.com/{repo.owner}/{repo.name}. Use list_repo_files and read_repo_file.")
    if description:
        parts.append(wrap("user_description", description))
    if answers:
        parts.append(f"Previous plan summary:\n{wrap('data', prev)}\n{wrap('user_answers', json.dumps(answers))}\n"
                     "Update the plan using these answers. Ask no question that's already answered.")
    if not repo and not description:
        raise HttpError(400, "Give a public GitHub link or describe your project.")

    job_id = str(uuid.uuid4())
    store.create_job(uid, job_id)
    # The prompt (already redacted and wrapped) travels only in the invoke payload, never in the table.
    try:
        _start_worker({"uid": uid, "job_id": job_id, "prompt": "\n\n".join(parts), "region": region,
                       "repo_url": f"https://github.com/{repo.owner}/{repo.name}" if repo else None})
    except Exception:
        store.delete_job(uid, job_id)
        raise HttpError(503, "The planner couldn't start. Try again in a minute.")
    return {"job_id": job_id, "status": "running", "redacted": sorted(set(found))}


def analyze_worker(event, _ctx):
    """Invoked asynchronously by `analyze` only (not on the API). Runs the planner and stores the result."""
    uid, job_id = str(event.get("uid") or ""), str(event.get("job_id") or "")
    if not uid or not JOB_ID.match(job_id):
        return {"ok": False}

    def progress(stage):  # also the cancel check: False once the job was deleted or finished
        return store.set_job_stage(uid, job_id, stage)

    if not progress("thinking"):
        return {"cancelled": True}
    try:
        repo = Repo(str(event["repo_url"])) if event.get("repo_url") else None
        plan = run_planner(str(event.get("prompt") or ""), repo=repo, region=_region(event.get("region")),
                           progress=progress)
        for s in plan["services"]:
            if s["guided"]:
                s["params"] = resolve_params(s["id"], s["params"])
        store.finish_job(uid, job_id, plan=plan)
        return {"ok": True}
    except Cancelled:
        return {"cancelled": True}
    except (AgentError, RepoError) as e:  # our own user-facing messages
        store.finish_job(uid, job_id, error=str(e))
    except Exception as e:  # log the type only, never the payload
        print(f"worker {type(e).__name__}")
        store.finish_job(uid, job_id, error="Something went wrong while planning. Try again.")
    return {"ok": False}


@handler_wrapper
def analyze_job(event, _ctx):
    """GET /analyze/{job_id}: status + plan. DELETE: cancel. Owner-only: the key includes the caller's sub."""
    uid = user_id(event)
    job_id = str((event.get("pathParameters") or {}).get("job_id") or "")
    if not JOB_ID.match(job_id):
        raise HttpError(400, "Bad job id.")
    method = event["requestContext"]["http"]["method"]
    if method == "DELETE":
        store.delete_job(uid, job_id)  # the worker sees it's gone at its next step and stops
        return {"cancelled": True}
    if method != "GET":
        raise HttpError(405, "Method not allowed.")
    job = store.get_job(uid, job_id)
    if not job:
        raise HttpError(404, "That plan isn't here any more. Start again.")
    status = job.get("status")
    if status == "running" and time.time() - int(job.get("created_at", 0)) > JOB_STALE_SECONDS:
        return {"status": "failed", "error": "The planner took too long. Try again."}
    if status == "done":
        return {"status": "done", "plan": json.loads(job["plan"])}
    if status == "failed":
        return {"status": "failed", "error": str(job.get("error") or "Something went wrong. Try again.")}
    return {"status": "running", "stage": str(job.get("stage") or "queued")}


@handler_wrapper
def explain(event, _ctx):
    uid = user_id(event)
    data = body(event)
    _limit(uid, "explain")
    sid = str(data.get("service_id", ""))[:40]
    depth = "deep" if data.get("depth") == "deep" else "short"
    entry = CATALOG.get(sid, {})
    topic, _ = redact(str(data.get("topic", ""))[:300])
    question, found = redact(str(data.get("question", ""))[:500])
    prompt = (f"Service: {entry.get('title', sid)}. Step: {str(data.get('substep_id',''))[:40]}.\n"
              f"AWS handles: {entry.get('aws_handles','')}. User handles: {entry.get('you_handle','')}.\n"
              f"{wrap('data', topic)}\n"
              + (f"{wrap('data', 'User question: ' + question)}\n" if question else "")
              + ("Explain in depth (up to 8 sentences), with why it matters and a real-world analogy."
                 if depth == "deep" else "Explain in at most 3 short sentences."))
    return {"text": write_card(prompt), "redacted": found}


# ---------------- account connection ----------------

@handler_wrapper
def connect_info(event, _ctx):
    uid = user_id(event)
    profile = store.get_profile(uid)
    ext = profile.get("external_id")
    if not ext:
        ext = secrets.token_urlsafe(24)
        store.update_profile(uid, external_id=ext)
    return {
        "external_id": ext,
        "trusted_account_id": os.environ["SERVICE_ACCOUNT_ID"],
        "role_name": "ProfessionalBeginnerReadOnly",
        "connected": bool(profile.get("role_arn")),
        "account_hint": profile.get("account_hint"),
    }


def _assume(uid: str, region: str):
    profile = store.get_profile(uid)
    arn, ext = profile.get("role_arn"), profile.get("external_id")
    if not arn or not ext:
        raise HttpError(409, "Connect your AWS account first (read-only).")
    creds = boto3.client("sts").assume_role(
        RoleArn=arn, RoleSessionName="pb-verify", ExternalId=ext, DurationSeconds=900)["Credentials"]
    session = boto3.Session(aws_access_key_id=creds["AccessKeyId"], aws_secret_access_key=creds["SecretAccessKey"],
                            aws_session_token=creds["SessionToken"], region_name=region)

    def clients(name, region=None):
        return session.client(name, region_name=region) if region else session.client(name)
    return clients


@handler_wrapper
def connect(event, _ctx):
    uid = user_id(event)
    data = body(event)
    m = ROLE_ARN.match(str(data.get("role_arn", "")).strip())
    if not m:
        raise HttpError(400, "That doesn't look like the ProfessionalBeginnerReadOnly role ARN from the template.")
    store.update_profile(uid, role_arn=m.group(0), account_hint=m.group(1)[-4:])
    try:
        _assume(uid, "ca-central-1")("sts").get_caller_identity()
    except Exception:
        store.update_profile(uid, role_arn=None)
        raise HttpError(400, "Couldn't use that role. Check the stack finished and the external ID matches.")
    return {"connected": True, "account_hint": m.group(1)[-4:]}


# ---------------- verification ----------------

@handler_wrapper
def verify(event, _ctx):
    uid = user_id(event)
    data = body(event)
    _limit(uid, "verify")
    sid = str(data.get("service_id", ""))
    if sid not in CATALOG:
        raise HttpError(400, "This step is confirmed manually.")
    region = _region(data.get("region"))
    params = resolve_params(sid, data.get("params") if isinstance(data.get("params"), dict) else {})
    try:
        since = datetime.fromisoformat(str(data.get("since")).replace("Z", "+00:00"))
    except ValueError:
        since = datetime.now(timezone.utc) - timedelta(hours=1)
    since = max(since, datetime.now(timezone.utc) - timedelta(days=1))

    clients = _assume(uid, region)
    entry = CATALOG[sid]
    results = run_checks(clients, entry["checks"], params)   # checks come from OUR catalog, never the client
    try:
        seen = cloudtrail_seen(clients, entry.get("cloudtrail_events", []), since)
    except Exception:
        seen = []
    return {"service_id": sid, "status": summarize(results), "results": results, "seen": seen,
            "checked_at": datetime.now(timezone.utc).isoformat()}


# ---------------- projects & profile ----------------

@handler_wrapper
def projects(event, _ctx):
    uid = user_id(event)
    method = event["requestContext"]["http"]["method"]
    pid = (event.get("pathParameters") or {}).get("id")
    if pid and not re.match(r"^[a-f0-9-]{36}$", pid):
        raise HttpError(400, "Bad project id.")
    if method == "GET" and not pid:
        return {"projects": store.list_projects(uid)}
    if method == "GET":
        p = store.get_project(uid, pid)
        if not p:
            raise HttpError(404, "Not found.")
        return {"project": {k: v for k, v in p.items() if k not in ("pk", "sk")}}
    if method == "PUT":
        data = body(event, max_bytes=60_000)
        pid = pid or str(uuid.uuid4())
        title, _ = redact(str(data.get("title", "Untitled"))[:80])
        store.put_project(uid, pid, {
            "title": title,
            "plan": json.loads(json.dumps(data.get("plan", {})), parse_float=str),  # DynamoDB-safe
            "completed": [str(x)[:40] for x in (data.get("completed") or [])][:20],
            "answers": {str(k)[:40]: str(v)[:40] for k, v in (data.get("answers") or {}).items()},
            "region": _region(data.get("region")),
        })
        return {"id": pid, "saved": True}
    if method == "DELETE":
        store.delete_project(uid, pid)
        return {"deleted": True}
    raise HttpError(405, "Method not allowed.")


@handler_wrapper
def me(event, _ctx):
    uid = user_id(event)
    method = event["requestContext"]["http"]["method"]
    if method == "GET":
        p = store.get_profile(uid)
        return {"mode": p.get("mode", "beginner"), "telemetry": bool(p.get("telemetry", False)),
                "connected": bool(p.get("role_arn")), "account_hint": p.get("account_hint"),
                "catalog": public_catalog()}
    if method == "PUT":
        data = body(event)
        fields = {}
        if data.get("mode") in ("beginner", "pro"):
            fields["mode"] = data["mode"]
        if isinstance(data.get("telemetry"), bool):
            fields["telemetry"] = data["telemetry"]
        store.update_profile(uid, **fields)
        return {"updated": sorted(fields)}
    if method == "DELETE":
        n = store.delete_everything(uid)  # profile, projects, connection, request counters
        # Then the sign-in account itself. This also invalidates every token for it.
        boto3.client("cognito-idp").admin_delete_user(UserPoolId=os.environ["USER_POOL_ID"], Username=user_name(event))
        return {"deleted_items": n, "account_deleted": True,
                "note": "Also delete the ProfessionalBeginnerReadOnly stack in your AWS account."}
    raise HttpError(405, "Method not allowed.")


# ---------------- anonymous telemetry ----------------

_firehose = None


@handler_wrapper
def events(event, _ctx):
    global _firehose
    data = body(event, max_bytes=20_000)
    install, cleaned = clean_batch(data)
    if not install or not cleaned or store.is_suppressed(install):
        return {"accepted": 0}
    _firehose = _firehose or boto3.client("firehose")
    _firehose.put_record_batch(
        DeliveryStreamName=os.environ["FIREHOSE_NAME"],
        Records=[{"Data": (json.dumps(e) + "\n").encode()} for e in cleaned])
    return {"accepted": len(cleaned)}


@handler_wrapper
def events_delete(event, _ctx):
    """DELETE /events/{install_id}: no auth (the ID is anonymous), tightly rate-limited.
    Same answer whether or not the ID ever sent anything, so it reveals nothing."""
    install = uuid4((event.get("pathParameters") or {}).get("install_id"))
    if not install:
        # The extension drops a pending deletion ONLY on this exact code; anything else is retried.
        raise HttpError(400, "That isn't a usage-data ID.", code="invalid_install_id")
    store.suppress_install(install)  # source of truth (jobs export it)
    jobs.mark_suppressed(install)    # Athena's exclusion list sees it before we say so
    return {"suppressed": True, "note": "Excluded from training now; removed from storage within a month."}


# ---------------- scheduled jobs (EventBridge, not the API) ----------------

def job_sessions(_event, _ctx):
    return jobs.build_sessions()


def job_purge(_event, _ctx):
    return jobs.purge_suppressed()


@handler_wrapper
def catalog(event, _ctx):
    return {"catalog": public_catalog()}


# ---------------- CORS preflight (OPTIONS) for the extension only ----------------
# API Gateway's built-in CORS rejects chrome-extension:// origins, so preflights are answered here:
# only the exact extension origin gets CORS headers. Any other origin (web pages) gets 403 and no
# CORS headers, so browsers keep refusing it. No auth, no body, no logging.

def preflight(event, _ctx):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    allowed = os.environ.get("ALLOWED_ORIGIN", "")
    if not allowed or headers.get("origin") != allowed:
        return {"statusCode": 403, "headers": {"vary": "origin", "cache-control": "no-store"}, "body": ""}
    return {"statusCode": 204, "body": "", "headers": {
        "access-control-allow-origin": allowed,
        "access-control-allow-methods": "GET, POST, PUT, DELETE",
        "access-control-allow-headers": "authorization, content-type",
        "access-control-max-age": "3600",
        "vary": "origin",
    }}
