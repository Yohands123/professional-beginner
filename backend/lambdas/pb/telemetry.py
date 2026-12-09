"""Anonymous, opt-in usage events for improving recommendations (the future
ML model). Allow-list only: any field or value not listed here is dropped,
so nothing personal can slip through even if a client sends it.
"""
import re
import uuid
from datetime import datetime, timezone

from .catalog import CATALOG

EVENT_TYPES = {
    "session_start", "question_answered", "plan_shown", "plan_edited", "step_started",
    "check_result", "explain_clicked", "step_skipped", "keep_anyway", "step_done", "session_end",
}
APP_TAGS = {
    "python", "node", "java", "go", "ruby", "php", "dotnet", "flask", "django", "fastapi", "express", "nextjs",
    "react", "spring", "rails", "postgres", "mysql", "mongodb", "redis", "dynamodb", "file_uploads", "auth",
    "payments", "ai", "ml_model", "websockets", "background_jobs", "static_site", "api_only", "docker", "serverless",
}
TOKEN = re.compile(r"^[a-z0-9_<>+\-.]{1,40}$")
MODES = {"beginner", "pro"}
REGIONS = {"ca-central-1", "us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ap-south-1"}


def _service(v):
    if v in CATALOG:
        return v
    return "custom" if isinstance(v, str) and v.startswith("custom-") else None


def _services(v):
    return sorted({s for s in (_service(x) for x in (v or [])[:15]) if s})


def clean_event(e: dict) -> dict | None:
    if not isinstance(e, dict) or e.get("type") not in EVENT_TYPES:
        return None
    out = {"type": e["type"], "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")}
    if e.get("mode") in MODES:
        out["mode"] = e["mode"]
    if e.get("region") in REGIONS:
        out["region"] = e["region"]
    s = _service(e.get("service_id"))
    if s:
        out["service_id"] = s
    for k in ("question_id", "answer_value", "check_name"):
        v = e.get(k)
        if isinstance(v, str) and TOKEN.match(v):
            out[k] = v
    if isinstance(e.get("check_ok"), bool):
        out["check_ok"] = e["check_ok"]
    if isinstance(e.get("seconds"), (int, float)):
        out["seconds"] = int(max(0, min(e["seconds"], 7200)))
    if isinstance(e.get("app_tags"), list):
        out["app_tags"] = sorted({t for t in e["app_tags"][:20] if t in APP_TAGS})
    for k in ("plan_services", "final_services"):
        if isinstance(e.get(k), list):
            out[k] = _services(e[k])
    return out


def clean_batch(payload: dict) -> tuple[str | None, list[dict]]:
    install = payload.get("install_id")
    try:
        install = str(uuid.UUID(str(install)))  # must be a random UUID, nothing else
    except (ValueError, TypeError):
        return None, []
    events = [c for c in (clean_event(e) for e in (payload.get("events") or [])[:50]) if c]
    for ev in events:
        ev["install_id"] = install
    return install, events
