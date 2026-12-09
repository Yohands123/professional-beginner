from copy import deepcopy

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
