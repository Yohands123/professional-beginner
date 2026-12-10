"""The plan contract between the model and everything else.

The model must return a plan through the `submit_plan` tool. We validate and
normalise it here, so the UI only ever renders well-formed, size-limited data.
"""
import re

from .catalog import CATALOG, MAX_CUSTOM_STEPS

PILLARS = {"security", "reliability", "performance", "cost", "operational", "sustainability"}
STATUSES = {"needed", "recommended"}

# What kind of app this is (used by the plan and by anonymous telemetry; nothing else is kept).
APP_TAGS = {
    "python", "node", "java", "go", "ruby", "php", "dotnet", "flask", "django", "fastapi", "express", "nextjs",
    "react", "spring", "rails", "postgres", "mysql", "mongodb", "redis", "dynamodb", "file_uploads", "auth",
    "payments", "ai", "ml_model", "websockets", "background_jobs", "static_site", "api_only", "docker", "serverless",
}

# Fixed vocabulary for questionnaire ids and option values. The planner is told to use it,
# and anonymous telemetry keeps ONLY these (anything else could carry identifying text).
QUESTION_IDS = {
    "traffic", "expected_users", "traffic_pattern", "needs_database", "database_engine", "file_uploads",
    "user_logins", "background_jobs", "realtime", "budget", "uptime", "compute_choice", "deploy_method",
    "custom_domain", "email_sending", "data_sensitivity", "backups", "environment", "region_preference",
}
ANSWER_VALUES = {
    "yes", "no", "not_sure", "none", "low", "medium", "high",
    "under_100", "100_1k", "1k_10k", "over_10k", "steady", "spiky",
    "postgres", "mysql", "mariadb", "dynamodb", "mongodb", "redis",
    "ec2", "lambda", "ecs", "lightsail", "static", "container",
    "single_az", "multi_az", "under_10", "10_50", "50_200", "over_200",
    "best_effort", "business_hours", "always_on", "dev", "prod", "both",
    "manual", "git_push", "docker", "public", "internal", "sensitive",
}

PLAN_SCHEMA = {
    "type": "object",
    "required": ["app_summary", "confidence", "services", "questions", "left_out"],
    "properties": {
        "app_summary": {"type": "string", "description": "One sentence: what the app is."},
        "app_tags": {"type": "array", "items": {"type": "string", "enum": sorted(APP_TAGS)},
                     "description": "What the app is built with / does, from the allowed list only."},
        "confidence": {"type": "number", "description": "0-1: how sure you are about the plan."},
        "questions": {
            "type": "array",
            "description": "Only questions whose answer would change the plan. Max 6.",
            "items": {
                "type": "object",
                "required": ["id", "text", "options", "recommended", "changes"],
                "properties": {
                    "id": {"type": "string"},
                    "text": {"type": "string"},
                    "why": {"type": "string"},
                    "options": {"type": "array", "items": {
                        "type": "object", "required": ["value", "label"],
                        "properties": {"value": {"type": "string"}, "label": {"type": "string"}}}},
                    "recommended": {"type": "string"},
                    "recommended_reason": {"type": "string"},
                    "changes": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "services": {
            "type": "array",
            "description": "In setup order (foundation first). Use catalog ids where possible.",
            "items": {
                "type": "object",
                "required": ["id", "title", "status", "why", "pillar", "est_monthly_usd"],
                "properties": {
                    "id": {"type": "string", "description": "Catalog id (vpc, security_group, ec2, rds, cloudwatch_alarm, s3_bucket, budget) or custom-<name>."},
                    "title": {"type": "string"},
                    "status": {"type": "string", "enum": sorted(STATUSES)},
                    "why": {"type": "string", "description": "One sentence, tied to evidence from the repo or answers."},
                    "pillar": {"type": "string", "enum": sorted(PILLARS)},
                    "est_monthly_usd": {"type": "number"},
                    "params": {"type": "object", "description": "Catalog params, e.g. {\"name\": \"web-sg\", \"instance_type\": \"t3.micro\"}."},
                    "custom_steps": {"type": "array", "items": {"type": "string"},
                                     "description": "Only for custom-* services: up to 5 short console steps."},
                },
            },
        },
        "left_out": {"type": "array", "description": "Notable services left out, incl. cheaper unguided options. Max 6.",
                     "items": {
            "type": "object", "required": ["title", "why"],
            "properties": {"title": {"type": "string"}, "why": {"type": "string"},
                           "est_monthly_usd": {"type": "number", "description": "Its own monthly cost, if known."},
                           "cost_note": {"type": "string",
                                         "description": "Cost difference vs the plan, e.g. 'about $9/month less than EC2 + RDS'."}}}},
        "est_minutes": {"type": "integer"},
    },
}


class PlanError(ValueError):
    pass


_PARAM_VALUE = re.compile(r"^[A-Za-z0-9 ._:/()+-]{1,63}$")


def _params(sid: str, raw) -> dict:
    """Guided services keep only the catalog's own settings, with plain values. Custom services get none."""
    allowed = CATALOG.get(sid, {}).get("defaults", {})
    out = {}
    for k, v in (raw if isinstance(raw, dict) else {}).items():
        if k not in allowed or isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and 0 <= v <= 100000:
            out[k] = v
        elif isinstance(v, str) and _PARAM_VALUE.match(v.strip()) and not re.search(r"0\.0\.0\.0|::/0|\*", v):
            out[k] = v.strip()
    return out


def _s(v, n):
    if not isinstance(v, str):
        raise PlanError("expected text")
    return v.strip()[:n]


def _left_out(x: dict) -> dict:
    out = {"title": _s(x.get("title", ""), 60), "why": _s(x.get("why", ""), 160)}
    usd = x.get("est_monthly_usd")
    if isinstance(usd, (int, float)) and not isinstance(usd, bool) and 0 <= usd <= 100000:
        out["est_monthly_usd"] = round(float(usd), 2)
    if isinstance(x.get("cost_note"), str) and x["cost_note"].strip():
        out["cost_note"] = _s(x["cost_note"], 100)
    return out


def normalize_plan(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise PlanError("plan must be an object")
    services = []
    for i, s in enumerate((raw.get("services") or [])[:12]):
        sid = _s(s.get("id", ""), 40)
        if sid not in CATALOG and not sid.startswith("custom-"):
            sid = "custom-" + "".join(c for c in sid.lower() if c.isalnum() or c == "-")[:30]
        svc = {
            "id": sid,
            "title": _s(s.get("title", sid), 60),
            "status": s.get("status") if s.get("status") in STATUSES else "recommended",
            "why": _s(s.get("why", ""), 240),
            "pillar": s.get("pillar") if s.get("pillar") in PILLARS else "operational",
            "est_monthly_usd": round(max(0.0, min(float(s.get("est_monthly_usd") or 0), 100000.0)), 2),
            "params": _params(sid, s.get("params")),
            "order": i + 1,
            "guided": sid in CATALOG,
        }
        if not svc["guided"]:
            svc["custom_steps"] = [_s(x, 200) for x in (s.get("custom_steps") or [])[:MAX_CUSTOM_STEPS]]
        services.append(svc)
    if not services:
        raise PlanError("plan has no services")
    # Plan rules are enforced here, not trusted to the model (a repo README could try to change them):
    # one entry per id, and the budget alarm is always present and always last.
    seen, unique = set(), []
    for svc in services:
        if svc["id"] not in seen:
            seen.add(svc["id"])
            unique.append(svc)
    budget = next((x for x in unique if x["id"] == "budget"), None) or {
        "id": "budget", "title": CATALOG["budget"]["title"], "status": "recommended",
        "why": "So AWS emails you before you overspend.", "pillar": "cost", "est_monthly_usd": 0.0,
        "params": {}, "guided": True}
    services = [x for x in unique if x["id"] != "budget"][:11] + [budget]
    for i, svc in enumerate(services):
        svc["order"] = i + 1

    questions = []
    for q in (raw.get("questions") or [])[:6]:
        opts = [{"value": _s(o.get("value", ""), 40), "label": _s(o.get("label", ""), 60)}
                for o in (q.get("options") or [])[:5] if isinstance(o, dict)]
        values = {o["value"] for o in opts}
        if "not_sure" not in values:
            opts.append({"value": "not_sure", "label": "Not sure, pick for me"})
        rec = q.get("recommended")
        questions.append({
            "id": _s(q.get("id", f"q{len(questions)+1}"), 40),
            "text": _s(q.get("text", ""), 140),
            "why": _s(q.get("why", ""), 200),
            "options": opts,
            "recommended": rec if rec in values else (opts[0]["value"] if opts else "not_sure"),
            "recommended_reason": _s(q.get("recommended_reason", ""), 120),
            "changes": [_s(c, 40) for c in (q.get("changes") or [])[:6]],
        })

    total = round(sum(s["est_monthly_usd"] for s in services), 2)
    return {
        "app_summary": _s(raw.get("app_summary", ""), 200),
        "app_tags": sorted({t for t in (raw.get("app_tags") if isinstance(raw.get("app_tags"), list) else [])[:20]
                            if isinstance(t, str) and t in APP_TAGS}),
        "confidence": max(0.0, min(float(raw.get("confidence") or 0), 1.0)),
        "questions": questions,
        "services": services,
        "left_out": [_left_out(x) for x in (raw.get("left_out") or [])[:6] if isinstance(x, dict)],
        "est_monthly_usd": total,
        "est_minutes": int(raw.get("est_minutes") or 5 * len(services)),
    }
