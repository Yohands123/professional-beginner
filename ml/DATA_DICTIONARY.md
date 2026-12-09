# Usage event data dictionary

This table describes the fields emitted by `backend/lambdas/pb/telemetry.py` and stored under the schema in `backend/lambdas/pb/schema.py`. Missing or rejected optional fields are omitted. The server processes at most 50 events per batch.

| Field | Type | Allowed values | Example | Why collected | Recommender use |
| --- | --- | --- | --- | --- | --- |
| `schema_version` | integer, required | `2` | `2` | Identifies the event format | Selects supported events for export |
| `event_id` | UUID string, required | UUID v4, stored in canonical lowercase hyphenated form | `7814df87-0c39-400a-a309-7f053bb5c70f` | Identifies an individual event so retries can be deduplicated | Deduplication and deterministic ordering within a minute |
| `session_id` | UUID string, required | UUID v4, stored in canonical lowercase hyphenated form | `293bd525-5bc5-4574-b47b-a6c426226e17` | Groups events from one guide session without using an account ID | Groups events before creating a training row |
| `type` | string, required | `session_start`, `question_answered`, `plan_shown`, `plan_edited`, `step_started`, `check_result`, `explain_clicked`, `step_skipped`, `keep_anyway`, `step_done`, `session_end` | `plan_shown` | Identifies the recorded action | Selects input and label events |
| `ts` | UTC minute string, server-generated | `YYYY-MM-DDTHH:MM` | `2026-12-08T20:05` | Orders events without recording seconds | Picks the shown and final plan |
| `install_id` | UUID string, batch-derived | UUID v4 parsed by Python's `uuid.UUID`, stored in canonical lowercase hyphenated form | `1d6a100e-ca24-4c2d-ba21-cc347e7acbbe` | Supports suppression and deletion by install | Counts distinct installs and excludes suppressed installs |
| `mode` | string | `beginner`, `pro` | `beginner` | Counts usage by explanation mode | None |
| `region` | string | `ca-central-1`, `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1`, `ap-south-1` | `ca-central-1` | Compares usage across supported regions | None |
| `service_id` | string | Catalog service ID or `custom`. See Service IDs below. | `ec2` | Associates a step or check with its service | None |
| `question_id` | string | A field from Question IDs below | `traffic` | Identifies the question an answer applies to | Part of the categorical question and answer pair |
| `answer_value` | string | A value from Answer values below | `not_sure` | Records the selected option | Part of the categorical question and answer pair |
| `check_name` | string | A check from Check names below | `ec2_imdsv2` | Identifies the configuration check | None |
| `check_ok` | boolean | `true`, `false` | `true` | Reports whether the check passed | None |
| `seconds` | integer | `0` through `7200`. Numeric input is clamped and fractional seconds are discarded. Booleans are rejected. | `45` | Measures elapsed time | None |
| `app_tags` | array of strings | The sanitizer filters the first 20 entries against App tags below, then deduplicates and sorts them | `["flask", "python"]` | Records approved technology and architecture categories | Binary feature per approved tag |
| `plan_services` | array of strings | The sanitizer filters and normalizes the first 15 entries as described under Service IDs, then deduplicates and sorts them | `["budget", "ec2"]` | Records the services originally shown | Reference recommendations |
| `final_services` | array of strings | Same filtering, normalization and limits as `plan_services` | `["ec2"]` | Records the services the user kept | Binary training label per service |

## Service IDs

`vpc`, `security_group`, `ec2`, `rds`, `cloudwatch_alarm`, `s3_bucket`, `budget`, and `custom`. The sanitizer converts IDs starting with `custom-` to `custom` and drops other unrecognized IDs.

## App tags

`python`, `node`, `java`, `go`, `ruby`, `php`, `dotnet`, `flask`, `django`, `fastapi`, `express`, `nextjs`, `react`, `spring`, `rails`, `postgres`, `mysql`, `mongodb`, `redis`, `dynamodb`, `file_uploads`, `auth`, `payments`, `ai`, `ml_model`, `websockets`, `background_jobs`, `static_site`, `api_only`, `docker`, `serverless`.

## Question IDs

`traffic`, `expected_users`, `traffic_pattern`, `needs_database`, `database_engine`, `file_uploads`, `user_logins`, `background_jobs`, `realtime`, `budget`, `uptime`, `compute_choice`, `deploy_method`, `custom_domain`, `email_sending`, `data_sensitivity`, `backups`, `environment`, `region_preference`.

## Answer values

`yes`, `no`, `not_sure`, `none`, `low`, `medium`, `high`, `under_100`, `100_1k`, `1k_10k`, `over_10k`, `steady`, `spiky`, `postgres`, `mysql`, `mariadb`, `dynamodb`, `mongodb`, `redis`, `ec2`, `lambda`, `ecs`, `lightsail`, `static`, `container`, `single_az`, `multi_az`, `under_10`, `10_50`, `50_200`, `over_200`, `best_effort`, `business_hours`, `always_on`, `dev`, `prod`, `both`, `manual`, `git_push`, `docker`, `public`, `internal`, `sensitive`.

## Check names

`alarm_exists`, `budget_exists`, `ec2_imdsv2`, `ec2_running`, `ec2_type_is`, `ec2_uses_sg`, `no_nat_gateway`, `rds_encrypted`, `rds_exists`, `rds_not_public`, `rds_port_only_from_sg`, `s3_bucket_exists`, `s3_public_blocked`, `sg_allows_port_from_anywhere`, `sg_exists`, `sg_ssh_not_open_to_world`, `subnets_in_two_azs`, `vpc_exists`.

## Storage

`dt` is a storage partition derived by Firehose from the UTC delivery date. Version 2 events use Snappy Parquet under `events_v2/dt=YYYY-MM-DD/`. The partition is used for retention and query filtering.
