import uuid

import pytest

from pb.schema import SCHEMA_VERSION
from pb.telemetry import clean_batch, clean_event


def event(**fields):
    return {
        "type": "plan_shown",
        "schema_version": SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "session_id": str(uuid.uuid4()),
        **fields,
    }


def test_unknown_fields_are_dropped():
    clean = clean_event(event(mode="pro", debug_extra="ignore me"))
    assert clean["mode"] == "pro"
    assert "debug_extra" not in clean
    assert "ts" in clean


def test_bad_install_id_rejects_entire_batch():
    assert clean_batch({"install_id": "invalid", "events": [event()]}) == (None, [])


def test_install_id_must_be_random_uuid():
    version_one = "00000000-0000-1000-8000-000000000000"
    assert clean_batch({"install_id": version_one, "events": [event()]}) == (None, [])


@pytest.mark.parametrize(("field", "value"), [
    ("schema_version", None),
    ("schema_version", 1),
    ("event_id", "not-a-uuid"),
    ("session_id", "00000000-0000-1000-8000-000000000000"),
])
def test_event_requires_the_v2_envelope(field, value):
    assert clean_event(event(**{field: value})) is None


def test_event_ids_are_normalized():
    raw = event()
    clean = clean_event(raw | {"event_id": raw["event_id"].upper(), "session_id": raw["session_id"].upper()})
    assert clean["schema_version"] == SCHEMA_VERSION
    assert clean["event_id"] == raw["event_id"]
    assert clean["session_id"] == raw["session_id"]


def test_answer_value_does_not_include_free_text():
    clean = clean_event(event(type="question_answered", question_id="traffic",
                              answer_value="This is a free text response."))
    assert clean["question_id"] == "traffic"
    assert "answer_value" not in clean


def test_telemetry_rejects_unapproved_answer_option():
    clean = clean_event(event(type="question_answered", question_id="traffic",
                              answer_value="unrecognized_option"))
    assert "answer_value" not in clean


def test_custom_service_names_are_collapsed_and_unrecognized_ids_dropped():
    clean = clean_event(event(service_id="custom-queue", plan_services=["ec2", "custom-queue",
                                                                       "custom-cache", "unknown"]))
    assert clean["service_id"] == "custom"
    assert clean["plan_services"] == ["custom", "ec2"]


def test_app_tags_are_filtered_and_deduplicated():
    clean = clean_event(event(app_tags=["python", "project-name", "api_only", "python", {}]))
    assert clean["app_tags"] == ["api_only", "python"]
