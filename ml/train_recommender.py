#!/usr/bin/env python3
"""Train a service recommender from the four columns exported by training_data.sql."""

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from joblib import dump
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.metrics import classification_report
from sklearn.model_selection import train_test_split
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import MultiLabelBinarizer


APP_TAGS = frozenset("""
    python node java go ruby php dotnet flask django fastapi express nextjs react spring rails
    postgres mysql mongodb redis dynamodb file_uploads auth payments ai ml_model websockets
    background_jobs static_site api_only docker serverless
""".split())
QUESTIONS = frozenset("""
    traffic expected_users traffic_pattern needs_database database_engine file_uploads
    user_logins background_jobs realtime budget uptime compute_choice deploy_method
    custom_domain email_sending data_sensitivity backups environment region_preference
""".split())
ANSWER_VALUES = frozenset("""
    yes no not_sure none low medium high under_100 100_1k 1k_10k over_10k steady spiky
    postgres mysql mariadb dynamodb mongodb redis ec2 lambda ecs lightsail static container
    single_az multi_az under_10 10_50 50_200 over_200 best_effort business_hours always_on
    dev prod both manual git_push docker public internal sensitive
""".split())
ANSWERS = frozenset(f"{question}={answer}" for question in QUESTIONS for answer in ANSWER_VALUES)
SERVICES = frozenset({
    "vpc", "security_group", "ec2", "rds", "cloudwatch_alarm", "s3_bucket", "budget", "custom",
})
CSV_COLUMNS = {"app_tags": APP_TAGS, "answers": ANSWERS, "plan_services": SERVICES, "final_services": SERVICES}
RANDOM_STATE = 42


class Session(NamedTuple):
    features: dict[str, int]
    final_services: list[str]


def read_sessions(path: Path) -> list[Session]:
    sessions = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        headers = reader.fieldnames or []
        if len(headers) != len(CSV_COLUMNS) or set(headers) != CSV_COLUMNS.keys():
            raise ValueError("Expected only app_tags, answers, plan_services and final_services columns.")
        for line, row in enumerate(reader, 2):
            if None in row:
                raise ValueError(f"Row {line} has unexpected columns.")
            values = {}
            for name, allowed in CSV_COLUMNS.items():
                try:
                    field = json.loads(row[name])
                except (json.JSONDecodeError, TypeError):
                    raise ValueError(f"Row {line} has invalid JSON in {name}.") from None
                if not isinstance(field, list) or any(
                    not isinstance(item, str) or item not in allowed for item in field
                ):
                    raise ValueError(f"Row {line} contains an unapproved value in {name}.")
                values[name] = field
            sessions.append(make_session(values["app_tags"], values["answers"], values["final_services"]))
    return sessions


def make_session(app_tags: list[str], answers: list[str], services: list[str]) -> Session:
    features = {f"tag={tag}": 1 for tag in app_tags}
    features.update({f"answer={answer}": 1 for answer in answers})
    return Session(features, services)


def synthetic_sessions() -> list[Session]:
    examples = (
        (["python", "postgres"], ["vpc", "security_group", "ec2", "rds"]),
        (["nextjs", "static_site"], ["s3_bucket", "budget"]),
        (["node", "api_only"], ["ec2", "cloudwatch_alarm"]),
        (["docker", "background_jobs"], ["custom", "cloudwatch_alarm", "budget"]),
    )
    return [
        make_session(tags, ["traffic=not_sure"] if i % 2 else [], services)
        for tags, services in examples
        for i in range(60)
    ]


def train(sessions: list[Session]) -> dict:
    if len(sessions) < 5:
        raise ValueError("At least five sessions are needed for a train/test split.")
    features, services = zip(*sessions)
    labels = MultiLabelBinarizer(classes=sorted(SERVICES))
    targets = labels.fit_transform(services)
    train_features, test_features, train_targets, test_targets = train_test_split(
        features, targets, test_size=0.25, random_state=RANDOM_STATE
    )
    if not any(train_features):
        raise ValueError("The training split has no approved features.")
    model = make_pipeline(
        DictVectorizer(sparse=False),
        OneVsRestClassifier(GradientBoostingClassifier(random_state=RANDOM_STATE)),
    )
    model.fit(train_features, train_targets)
    print(classification_report(
        test_targets, model.predict(test_features), target_names=labels.classes_, zero_division=0,
    ))
    return {"model": model, "services": tuple(labels.classes_)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, nargs="?", help="Athena CSV export from training_data.sql.")
    parser.add_argument("--output", type=Path, default=Path("model.joblib"))
    parser.add_argument("--dry-run", action="store_true", help="Train on synthetic sessions without saving a model.")
    args = parser.parse_args()
    if args.dry_run == (args.csv is not None):
        parser.error("Supply an Athena CSV or use --dry-run.")

    try:
        sessions = synthetic_sessions() if args.dry_run else read_sessions(args.csv)
        artifact = train(sessions)
        if not args.dry_run:
            with TemporaryDirectory(dir=args.output.parent) as directory:
                pending = Path(directory) / args.output.name
                dump(artifact, pending, compress=3)
                pending.replace(args.output)
            print(f"Saved {args.output}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Training failed: {error}\n")


if __name__ == "__main__":
    main()
