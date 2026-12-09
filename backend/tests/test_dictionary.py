import re
import uuid
from pathlib import Path

from pb import telemetry
from pb.schema import EVENT_COLUMNS, SCHEMA_VERSION


DICTIONARY = Path(__file__).resolve().parents[2] / "ml" / "DATA_DICTIONARY.md"


class EventProbe(dict):
    """Record optional fields the sanitizer checks even if our sample omits them."""

    def __init__(self, fields):
        super().__init__(fields)
        self.fields_read = set()

    def get(self, key, default=None):
        self.fields_read.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.fields_read.add(key)
        return super().__getitem__(key)


def test_dictionary_covers_sanitized_event_fields():
    fields = re.findall(r"^\| `([a-z_]+)` \|", DICTIONARY.read_text(encoding="utf-8"), re.MULTILINE)
    assert len(fields) == len(set(fields)), "The dictionary contains duplicate event fields"
    documented = set(fields)
    session_id = str(uuid.uuid4())
    probes = [
        EventProbe({
            "type": kind,
            "schema_version": SCHEMA_VERSION,
            "event_id": str(uuid.uuid4()),
            "session_id": session_id,
            "mode": "beginner",
            "region": "ca-central-1",
            "service_id": "ec2",
            "question_id": "traffic",
            "answer_value": "not_sure",
            "check_name": "ec2_imdsv2",
            "check_ok": True,
            "seconds": 45,
            "app_tags": ["python"],
            "plan_services": ["budget", "ec2"],
            "final_services": ["ec2"],
            "unlisted_field": "drop this",
        })
        for kind in sorted(telemetry.EVENT_TYPES)
    ]
    _, sanitized = telemetry.clean_batch({
        "install_id": "1d6a100e-ca24-4c2d-ba21-cc347e7acbbe",
        "events": probes,
    })
    assert len(sanitized) == len(probes)
    emitted = set().union(*sanitized)
    read = set().union(*(probe.fields_read for probe in probes))
    assert emitted == documented == {name for name, _ in EVENT_COLUMNS}
    assert read <= documented, f"Document and check additional input fields: {read - documented}"


def test_documented_vocabularies_match_the_sanitizer():
    document = DICTIONARY.read_text(encoding="utf-8")
    for heading, vocabulary in {
        "App tags": telemetry.APP_TAGS,
        "Question IDs": telemetry.QUESTION_IDS,
        "Answer values": telemetry.ANSWER_VALUES,
        "Check names": telemetry.CHECK_NAMES,
    }.items():
        section = document.split(f"## {heading}\n\n", 1)[1].split("\n\n", 1)[0]
        assert set(re.findall(r"`([a-z0-9_]+)`", section)) == vocabulary, heading
