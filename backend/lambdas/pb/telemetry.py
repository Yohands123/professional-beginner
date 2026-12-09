"""Anonymous, opt-in usage events for improving recommendations (the future
ML model). Allow-list only: any field or value not listed here is dropped,
so nothing personal can slip through even if a client sends it.
"""
import uuid
from datetime import datetime, timezone

from .catalog import CATALOG
from .plan import ANSWER_VALUES, APP_TAGS, QUESTION_IDS
from .schema import SCHEMA_VERSION

EVENT_TYPES = {
    "session_start", "question_answered", "plan_shown", "plan_edited", "step_started",
    "check_result", "explain_clicked", "step_skipped", "keep_anyway", "step_done", "session_end",
}
MODES = {"beginner", "pro"}
CHECK_NAMES = {c["name"] for e in CATALOG.values() for c in e["checks"]}
REGIONS = {"ca-central-1", "us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ap-south-1"}


def _service(v):
    if not isinstance(v, str):
        return None
    if v in CATALOG:
        return v
    return "custom" if v.startswith("custom-") else None


def _services(v):
    if not isinstance(v, list):
        return []
    return sorted({s for s in (_service(x) for x in v[:15]) if s})


def uuid4(v) -> str | None:
    """Canonical form of a random (version 4) UUID, else None."""
    if not isinstance(v, str) or len(v) > 40:
        return None
    try:
        u = uuid.UUID(v)
    except ValueError:
        return None
    return str(u) if u.version == 4 else None


def clean_event(e: dict) -> dict | None:
    if not isinstance(e, dict) or not isinstance(e.get("type"), str) or e["type"] not in EVENT_TYPES:
        return None
    # v2 envelope: required, so every stored row can be deduplicated and grouped by session.
    if e.get("schema_version") != SCHEMA_VERSION or isinstance(e.get("schema_version"), bool):
        return None
    event_id, session_id = uuid4(e.get("event_id")), uuid4(e.get("session_id"))
    if not event_id or not session_id:
        return None
    out = {"schema_version": SCHEMA_VERSION, "event_id": event_id, "session_id": session_id,
           "type": e["type"], "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")}
    if isinstance(e.get("mode"), str) and e["mode"] in MODES:
        out["mode"] = e["mode"]
    if isinstance(e.get("region"), str) and e["region"] in REGIONS:
        out["region"] = e["region"]
    s = _service(e.get("service_id"))
    if s:
        out["service_id"] = s
    # Fixed vocabularies only: an arbitrary token could carry identifying text.
    for k, allowed in (("question_id", QUESTION_IDS), ("answer_value", ANSWER_VALUES), ("check_name", CHECK_NAMES)):
        v = e.get(k)
        if isinstance(v, str) and v in allowed:
            out[k] = v
    if isinstance(e.get("check_ok"), bool):
        out["check_ok"] = e["check_ok"]
    if isinstance(e.get("seconds"), (int, float)) and not isinstance(e["seconds"], bool):
        out["seconds"] = int(max(0, min(e["seconds"], 7200)))
    if isinstance(e.get("app_tags"), list):
        out["app_tags"] = sorted({t for t in e["app_tags"][:20] if isinstance(t, str) and t in APP_TAGS})
    for k in ("plan_services", "final_services"):
        if isinstance(e.get(k), list):
            out[k] = _services(e[k])
    return out


def clean_batch(payload: dict) -> tuple[str | None, list[dict]]:
    install = uuid4(payload.get("install_id"))  # must be a random (version 4) UUID, nothing else
    if not install:
        return None, []
    raw = payload.get("events")
    events = [c for c in (clean_event(e) for e in (raw if isinstance(raw, list) else [])[:50]) if c]
    for ev in events:
        ev["install_id"] = install
    return install, events
