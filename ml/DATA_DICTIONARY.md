# Usage event data dictionary

This table describes the fields emitted by `backend/lambdas/pb/telemetry.py`. Missing or rejected optional fields are omitted. The server processes at most 50 events per batch. C9 adds version and event/session identifiers, which belong in this table when the sanitizer emits them.

| Field | Type | Allowed values | Example | Why collected | Recommender use |
| --- | --- | --- | --- | --- | --- |
| `type` | string, required | `session_start`, `question_answered`, `plan_shown`, `plan_edited`, `step_started`, `check_result`, `explain_clicked`, `step_skipped`, `keep_anyway`, `step_done`, `session_end` | `plan_shown` | Identifies the recorded action | Selects input and label events |
| `ts` | UTC minute string, server-generated | `YYYY-MM-DDTHH:MM` | `2026-12-08T20:05` | Orders events without recording seconds | Picks the shown and final plan |
| `install_id` | UUID string, batch-derived | A UUID parsed by Python's `uuid.UUID`, stored in canonical lowercase hyphenated form | `1d6a100e-ca24-4c2d-ba21-cc347e7acbbe` | Supports suppression and deletion by install | Counts distinct installs and excludes suppressed installs |
| `mode` | string | `beginner`, `pro` | `beginner` | Counts usage by explanation mode | None |
| `region` | string | `ca-central-1`, `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1`, `ap-south-1` | `ca-central-1` | Compares usage across supported regions | None |
| `service_id` | string | Catalog service ID or `custom`. See Service IDs below. | `ec2` | Associates a step or check with its service | None |
| `question_id` | string | Short token. See Tokens below. | `traffic` | Identifies the question an answer applies to | None in the initial export |
| `answer_value` | string | Short token. See Tokens below. | `not_sure` | Records the selected option | Whether the user chose `not_sure` |
| `check_name` | string | Short token. See Tokens below. | `ec2_imdsv2` | Identifies the configuration check | None |
| `check_ok` | boolean | `true`, `false` | `true` | Reports whether the check passed | None |
| `seconds` | integer | `0` through `7200`. Numeric input is clamped and fractional seconds are discarded. Python also accepts booleans here as integers. | `45` | Measures elapsed time | None |
| `app_tags` | array of strings | The sanitizer filters the first 20 entries against App tags below, then deduplicates and sorts them | `["flask", "python"]` | Records approved technology and architecture categories | Binary feature per approved tag |
| `plan_services` | array of strings | The sanitizer filters and normalizes the first 15 entries as described under Service IDs, then deduplicates and sorts them | `["budget", "ec2"]` | Records the services originally shown | Reference recommendations |
| `final_services` | array of strings | Same filtering, normalization and limits as `plan_services` | `["ec2"]` | Records the services the user kept | Binary training label per service |

## Service IDs

`vpc`, `security_group`, `ec2`, `rds`, `cloudwatch_alarm`, `s3_bucket`, `budget`, and `custom`. The sanitizer converts IDs starting with `custom-` to `custom` and drops other unrecognized IDs.

## App tags

`python`, `node`, `java`, `go`, `ruby`, `php`, `dotnet`, `flask`, `django`, `fastapi`, `express`, `nextjs`, `react`, `spring`, `rails`, `postgres`, `mysql`, `mongodb`, `redis`, `dynamodb`, `file_uploads`, `auth`, `payments`, `ai`, `ml_model`, `websockets`, `background_jobs`, `static_site`, `api_only`, `docker`, `serverless`.

## Tokens

The current sanitizer uses Python regex `^[a-z0-9_<>+\-.]{1,40}$` with `match`. The pattern checks the shape of the token. For training, the export separately checks against the approved answer value and omits question IDs and check names.

`dt` is a storage partition derived by Firehose from the UTC delivery date. It is used for retention and query filtering.
