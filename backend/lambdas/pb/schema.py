"""Usage-event storage schema (v2). One source of truth for the sanitizer, the Glue
table (Firehose converts JSON -> Parquet with it) and the Athena jobs.

Pure data: no AWS imports, so the CDK stack can import it too.
Every column must also be documented in ml/DATA_DICTIONARY.md.
"""

SCHEMA_VERSION = 2

# (column, Glue/Athena type) in table order. `dt` (yyyy-MM-dd) is the partition key, not a column.
EVENT_COLUMNS = [
    ("schema_version", "int"),
    ("event_id", "string"),        # UUID v4 per event, for dedupe
    ("session_id", "string"),      # UUID v4 per guide session; never linked to the account
    ("install_id", "string"),      # UUID v4 per browser install; deleted on opt-out
    ("type", "string"),
    ("ts", "string"),              # UTC, minute precision: YYYY-MM-DDTHH:MM
    ("mode", "string"),
    ("region", "string"),
    ("service_id", "string"),
    ("question_id", "string"),
    ("answer_value", "string"),
    ("check_name", "string"),
    ("check_ok", "boolean"),
    ("seconds", "int"),
    ("app_tags", "array<string>"),
    ("plan_services", "array<string>"),
    ("final_services", "array<string>"),
]

# Parquet (v2) lives under its own prefix so older JSON objects can never be read as Parquet.
EVENTS_PREFIX = "events_v2/"
SUPPRESSED_PREFIX = "suppressed/"

DATABASE = "pb_events"
EVENTS_TABLE = "events"
SUPPRESSED_TABLE = "suppressed_installs"   # Glue table over s3://<bucket>/suppressed/ (JSON lines)
SESSIONS_TABLE = "sessions"                # rebuilt daily by jobs.build_sessions()
