from copy import deepcopy

import pytest

from pb import agent


class Bedrock:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def converse(self, **request):
        self.calls.append(deepcopy(request))
        return {"output": {"message": {"role": "assistant", "content": next(self.responses)}}}


class Repo:
    def __init__(self):
        self.read = []

    def list_files(self):
        return ["requirements.txt"]

    def read_file(self, path):
        self.read.append(path)
        return "flask"


def tool(name, invocation_id, **inputs):
    return {"toolUse": {"toolUseId": invocation_id, "name": name, "input": inputs}}


def results(request):
    message = request["messages"][-1]
    assert message["role"] == "user"
    return {
        item["toolResult"]["toolUseId"]: item["toolResult"]["content"][0]["json"]
        for item in message["content"]
    }


PLAN = {
    "app_summary": " A Flask app. ", "confidence": 0.8, "questions": [], "left_out": [],
    "services": [{"id": "ec2", "title": "App server", "why": "Flask needs compute.",
                  "status": "needed", "pillar": "performance", "est_monthly_usd": 5}],
}


def test_planner_runs_tools_and_retries_invalid_plan(monkeypatch):
    def price(service, size, engine, region):
        assert (service, size, engine, region) == ("ec2", "t3.micro", "postgres", "us-east-1")
        return {"monthly_usd": 5}

    def unexpected_client(*args, **kwargs):
        raise AssertionError("Planner must use its injected client")

    monkeypatch.setattr(agent.pricing, "estimate", price)
    monkeypatch.setattr(agent.boto3, "client", unexpected_client)
    client = Bedrock(
        [tool("list_repo_files", "list"), tool("get_price", "price", service="ec2", size="t3.micro")],
        [tool("read_repo_file", "read", path="requirements.txt")],
        [tool("submit_plan", "invalid", services=[])],
        [tool("submit_plan", "valid", **PLAN)],
    )
    repo = Repo()

    plan = agent.run_planner("<user_description>A Flask app</user_description>", repo=repo,
                             region="us-east-1", client=client, model_id="test-analyzer")

    assert len(client.calls) == 4
    assert results(client.calls[1]) == {
        "list": {"files": ["requirements.txt"]},
        "price": {"monthly_usd": 5},
    }
    assert results(client.calls[2]) == {
        "read": {"content": '<repo_file path="requirements.txt">\nflask\n</repo_file>'},
    }
    assert repo.read == ["requirements.txt"]
    assert "plan has no services" in results(client.calls[3])["invalid"]["error"]
    assert plan["app_summary"] == "A Flask app."
    assert plan["est_monthly_usd"] == 5.0
    assert plan["services"][0]["guided"] is True


def test_prompt_only_planner_offers_no_repo_tools():
    client = Bedrock([tool("submit_plan", "valid", **PLAN)])
    agent.run_planner("<user_description>A web app</user_description>",
                      client=client, model_id="test-analyzer")
    [request] = client.calls
    assert {entry["toolSpec"]["name"] for entry in request["toolConfig"]["tools"]} == {
        "get_price", "submit_plan",
    }


class UnfinishedPlanner:
    """A fake model that always requests more work and honors each turn's token limit."""

    def __init__(self, tokens_per_reply):
        self.tokens_per_reply = tokens_per_reply
        self.limits = []
        self.outputs = []

    def converse(self, **request):
        limit = request["inferenceConfig"]["maxTokens"]
        self.limits.append(limit)
        tokens = min(self.tokens_per_reply, limit)
        self.outputs.append(tokens)
        return {
            "output": {"message": {"role": "assistant", "content": [
                tool("get_price", f"price-{len(self.limits)}", service="ec2", size="t3.micro"),
            ]}},
            "usage": {"outputTokens": tokens},
        }


@pytest.mark.parametrize(("tokens_per_reply", "expected_turns"), [(1, 8), (3000, 4)])
def test_runaway_planner_stops_at_turn_or_token_limit(monkeypatch, tokens_per_reply, expected_turns):
    monkeypatch.setattr(agent.pricing, "estimate", lambda *args: {"monthly_usd": 5})
    client = UnfinishedPlanner(tokens_per_reply)

    with pytest.raises(agent.AgentError, match="didn't finish"):
        agent.run_planner("Plan a web app.", client=client, model_id="test-analyzer")

    assert len(client.limits) == expected_turns
    assert all(0 < limit <= 3000 for limit in client.limits)
    assert sum(client.outputs) <= 12000


def test_planner_caps_the_final_request_to_the_remaining_token_budget(monkeypatch):
    monkeypatch.setattr(agent.pricing, "estimate", lambda *args: {"monthly_usd": 5})
    client = UnfinishedPlanner(2900)

    with pytest.raises(agent.AgentError, match="didn't finish"):
        agent.run_planner("Plan a web app.", client=client, model_id="test-analyzer")

    assert sum(client.outputs) <= 12000
    assert client.limits[-1] <= 12000 - sum(client.outputs[:-1])
