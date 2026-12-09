import json
from uuid import uuid4

import pytest

import handlers


@pytest.mark.parametrize("install_id", [None, "invalid", "00000000-0000-1000-8000-000000000000"])
def test_events_delete_rejects_non_v4_ids(monkeypatch, install_id):
    writes = []
    monkeypatch.setattr(handlers.store, "suppress_install", writes.append)
    monkeypatch.setattr(handlers.jobs, "mark_suppressed", writes.append)

    result = handlers.events_delete({"pathParameters": {"install_id": install_id}}, None)

    assert result["statusCode"] == 400
    assert writes == []


def test_events_delete_marks_athena_exclusion_before_acknowledging(monkeypatch):
    install_id = str(uuid4())
    writes = []
    monkeypatch.setattr(handlers.store, "suppress_install", lambda value: writes.append(("dynamodb", value)))
    monkeypatch.setattr(handlers.jobs, "mark_suppressed", lambda value: writes.append(("athena", value)))

    result = handlers.events_delete({"pathParameters": {"install_id": install_id.upper()}}, None)

    assert result["statusCode"] == 200
    assert json.loads(result["body"])["suppressed"] is True
    assert install_id not in result["body"]
    assert writes == [("dynamodb", install_id), ("athena", install_id)]
