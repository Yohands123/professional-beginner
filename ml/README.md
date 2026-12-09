# Recommender scaffold

Run the synthetic check locally with `python -m pip install scikit-learn` and `python ml/train_recommender.py --dry-run`. It fits the same model as the CSV path and prints held-out precision and recall for each service.

## When to train on usage data

Wait for a few thousand completed, opt-in sessions and the C9 storage and deletion controls. The export expects `schema_version = 1`, unique event IDs and per-session IDs in `pb_events.events`. Expose the current DynamoDB suppression list to Athena as `pb_events.suppressed_installs` with an `install_id` string column. Verify that deletion requests appear in that relation before running an export. Keep the Athena result location private and encrypted.

Run `training_data.sql` in Athena engine 3 and download the result as a CSV. It exports completed sessions with both a shown plan and a final service list. Sessions count as similar when their approved app tags and answer features match. Each group needs at least 20 distinct installs. The export contains JSON arrays and omits timestamps and IDs.

The planner currently generates arbitrary question IDs and answer values. The only fixed answer exported is whether the user chose `not_sure`. To add answer features, agree on a fixed set of question/answer pairs and update the sanitizer, query, data dictionary and trainer together.

Save the CSV outside the repo. Install scikit-learn, then run `python ml/train_recommender.py path/to/export.csv --output path/to/model.joblib`. The report uses a held-out random sample of sessions. Review precision, recall and support for each service. The output contains the fitted pipeline and its service columns in order. Keep the export and model private and load only artifacts you trust.

## Planner integration later

The planner will pass approved app tags and answers into the model first, then use its per-service probabilities as suggestions. Calibrate thresholds on held-out data before using them. Claude can handle low-confidence cases and the generic `custom` label. The displayed plan provides a record of the original recommendations, and the user's final service choices supply the training labels.
