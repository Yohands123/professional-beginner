import pytest

from pb.plan import PlanError, normalize_plan


def service(**overrides):
    return {
        "id": "ec2", "title": "App server", "status": "needed", "pillar": "performance",
        "why": "The web process needs compute.", "est_monthly_usd": 8.126,
        "params": {"instance_type": "t3.micro"}, **overrides,
    }


def test_normalize_valid_plan():
    plan = normalize_plan({
        "app_summary": " A web app. ", "confidence": 0.8,
        "services": [service(), service(id="budget", est_monthly_usd=0)],
        "questions": [], "left_out": [{"title": "Database", "why": "No persistent data."}],
    })
    assert plan["app_summary"] == "A web app."
    assert plan["confidence"] == 0.8
    assert plan["services"][0] == {**service(), "est_monthly_usd": 8.13, "order": 1, "guided": True}
    assert plan["services"][1]["order"] == 2
    assert plan["questions"] == []
    assert plan["left_out"] == [{"title": "Database", "why": "No persistent data."}]
    assert plan["est_monthly_usd"] == 8.13
    assert plan["est_minutes"] == 10


def test_unknown_service_is_custom_and_defaults_invalid_fields():
    plan = normalize_plan({"services": [service(
        id="New Service!", status="maybe", pillar="other", custom_steps=["Open the console."],
    )]})
    result, budget = plan["services"]
    assert result["id"] == "custom-newservice"
    assert result["guided"] is False
    assert result["status"] == "recommended"
    assert result["pillar"] == "operational"
    assert result["custom_steps"] == ["Open the console."]
    assert budget["id"] == "budget"
    assert budget["status"] == "recommended"


def test_text_is_trimmed_and_truncated():
    long = "x" * 300
    plan = normalize_plan({"app_summary": f" {long} ", "services": [service(title=long, why=long)]})
    assert plan["app_summary"] == long[:200]
    assert plan["services"][0]["title"] == long[:60]
    assert plan["services"][0]["why"] == long[:240]


def test_question_adds_not_sure_and_uses_valid_recommendation():
    [question] = normalize_plan({
        "services": [service()],
        "questions": [{"id": "traffic", "text": "How busy is the app?", "recommended": "invalid",
                       "options": [{"value": "low", "label": "Low"}], "changes": ["ec2"]}],
    })["questions"]
    assert question["options"] == [
        {"value": "low", "label": "Low"},
        {"value": "not_sure", "label": "Not sure, pick for me"},
    ]
    assert question["recommended"] == "low"


def test_empty_services_are_rejected():
    with pytest.raises(PlanError, match="plan has no services"):
        normalize_plan({"services": []})


@pytest.mark.parametrize("includes_budget", [False, True])
def test_budget_is_present_and_last(includes_budget):
    services = [service(), service(id="rds")]
    if includes_budget:
        services.insert(0, service(id="budget"))
    plan = normalize_plan({"services": services})
    assert [entry["id"] for entry in plan["services"]] == ["ec2", "rds", "budget"]
    assert [entry["order"] for entry in plan["services"]] == [1, 2, 3]
