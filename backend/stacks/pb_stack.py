"""ProfessionalBeginner backend, as code.

Cognito (sign-in) -> HTTP API (JWT auth, throttling) -> Lambda -> Bedrock / DynamoDB / user's read-only role
Anonymous opt-in events -> Firehose (JSON -> Parquet) -> S3 (SSE-KMS, dt= partitions) -> Glue -> Athena
Scheduled jobs: daily sessions table (CTAS), monthly purge of suppressed installs
Budget alarm on this account so Bedrock usage can't surprise you.
"""
from aws_cdk import (
    Aws, CfnOutput, Duration, RemovalPolicy, Stack,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_authorizers as authz,
    aws_apigatewayv2_integrations as integ,
    aws_athena as athena,
    aws_bedrock as bedrock,
    aws_budgets as budgets,
    aws_cognito as cognito,
    aws_dynamodb as ddb,
    aws_events as events,
    aws_events_targets as targets,
    aws_glue as glue,
    aws_iam as iam,
    aws_kinesisfirehose as firehose,
    aws_kms as kms,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
)
from constructs import Construct

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambdas"))
from pb import schema  # noqa: E402  (pure data, shared with the Lambdas)


class ProfessionalBeginnerStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, extension_id: str, auth_domain_prefix: str,
                 analyzer_model_id: str, writer_model_id: str, alert_email: str, monthly_budget_usd: int, **kw):
        super().__init__(scope, cid, **kw)

        extension_origin = f"chrome-extension://{extension_id}"
        redirect = f"https://{extension_id}.chromiumapp.org/"

        # ---------- data ----------
        table = ddb.Table(self, "Main",
                          partition_key=ddb.Attribute(name="pk", type=ddb.AttributeType.STRING),
                          sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
                          billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
                          time_to_live_attribute="ttl",
                          point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                              point_in_time_recovery_enabled=True),
                          removal_policy=RemovalPolicy.DESTROY)

        # ---------- sign-in ----------
        # Invite only: every user's AI usage is billed to this account, so testers are added by hand
        # (admin-create-user). Cognito emails them a temporary password; the hosted UI shows no sign-up link.
        pool = cognito.UserPool(self, "Users",
                                self_sign_up_enabled=False,
                                user_invitation=cognito.UserInvitationConfig(
                                    email_subject="Your ProfessionalBeginner invite",
                                    email_body="You're invited to try ProfessionalBeginner. Sign in from the extension "
                                               "with {username} and this temporary password: {####} "
                                               "You'll choose your own password the first time."),
                                sign_in_aliases=cognito.SignInAliases(email=True),
                                auto_verify=cognito.AutoVerifiedAttrs(email=True),
                                password_policy=cognito.PasswordPolicy(min_length=10),
                                account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
                                removal_policy=RemovalPolicy.DESTROY)
        domain = pool.add_domain("Domain", cognito_domain=cognito.CognitoDomainOptions(domain_prefix=auth_domain_prefix))
        client = pool.add_client("Extension",
                                 generate_secret=False,
                                 auth_flows=cognito.AuthFlow(user_srp=True),
                                 o_auth=cognito.OAuthSettings(
                                     flows=cognito.OAuthFlows(authorization_code_grant=True),
                                     scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
                                     callback_urls=[redirect], logout_urls=[redirect]),
                                 access_token_validity=Duration.hours(1),
                                 id_token_validity=Duration.hours(1),
                                 refresh_token_validity=Duration.days(30),
                                 prevent_user_existence_errors=True)

        # ---------- telemetry pipeline (anonymous, opt-in), schema v2 ----------
        # Firehose (JSON in) -> Parquet via the Glue table -> S3 (SSE-KMS, dt= partitions) -> Athena.
        events_key = kms.Key(self, "EventsKey", enable_key_rotation=True,
                             description="ProfessionalBeginner anonymous usage events")
        events_bucket = s3.Bucket(self, "Events",
                                  encryption=s3.BucketEncryption.KMS, encryption_key=events_key, bucket_key_enabled=True,
                                  block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                                  enforce_ssl=True,
                                  lifecycle_rules=[
                                      s3.LifecycleRule(id="retention-12-months", expiration=Duration.days(365)),
                                      s3.LifecycleRule(id="athena-results", prefix="athena-results/", expiration=Duration.days(7)),
                                      s3.LifecycleRule(id="staging", prefix="staging/", expiration=Duration.days(2)),
                                      s3.LifecycleRule(id="errors", prefix="errors/", expiration=Duration.days(30)),
                                      s3.LifecycleRule(id="multipart", abort_incomplete_multipart_upload_after=Duration.days(1)),
                                  ],
                                  # No auto-delete helper Lambda (it needs wildcard S3 actions). The bucket is
                                  # kept on `cdk destroy`; README explains how to empty and delete it.
                                  removal_policy=RemovalPolicy.RETAIN)
        bucket_arn, objects_arn = events_bucket.bucket_arn, events_bucket.arn_for_objects("*")
        glue_arns = [f"arn:aws:glue:{Aws.REGION}:{Aws.ACCOUNT_ID}:catalog",
                     f"arn:aws:glue:{Aws.REGION}:{Aws.ACCOUNT_ID}:database/{schema.DATABASE}",
                     f"arn:aws:glue:{Aws.REGION}:{Aws.ACCOUNT_ID}:table/{schema.DATABASE}/*"]
        key_use = iam.PolicyStatement(actions=["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"],
                                      resources=[events_key.key_arn])

        glue_db = glue.CfnDatabase(self, "EventsDb", catalog_id=Aws.ACCOUNT_ID,
                                   database_input=glue.CfnDatabase.DatabaseInputProperty(name=schema.DATABASE))
        col = lambda n, t="string": glue.CfnTable.ColumnProperty(name=n, type=t)  # noqa: E731
        glue_table = glue.CfnTable(self, "EventsTable", catalog_id=Aws.ACCOUNT_ID, database_name=schema.DATABASE,
            table_input=glue.CfnTable.TableInputProperty(
                name=schema.EVENTS_TABLE, table_type="EXTERNAL_TABLE",
                parameters={"classification": "parquet", "schema_version": str(schema.SCHEMA_VERSION),
                            "projection.enabled": "true", "projection.dt.type": "date",
                            "projection.dt.format": "yyyy-MM-dd", "projection.dt.range": "2026-01-01,NOW",
                            "storage.location.template": f"s3://{events_bucket.bucket_name}/{schema.EVENTS_PREFIX}dt=${{dt}}/"},
                partition_keys=[col("dt")],
                storage_descriptor=glue.CfnTable.StorageDescriptorProperty(
                    location=f"s3://{events_bucket.bucket_name}/{schema.EVENTS_PREFIX}",
                    input_format="org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat",
                    output_format="org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat",
                    serde_info=glue.CfnTable.SerdeInfoProperty(
                        serialization_library="org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"),
                    columns=[col(n, t) for n, t in schema.EVENT_COLUMNS])))
        glue_table.add_dependency(glue_db)
        suppressed_glue = glue.CfnTable(self, "SuppressedGlueTable", catalog_id=Aws.ACCOUNT_ID, database_name=schema.DATABASE,
            table_input=glue.CfnTable.TableInputProperty(
                name=schema.SUPPRESSED_TABLE, table_type="EXTERNAL_TABLE", parameters={"classification": "json"},
                storage_descriptor=glue.CfnTable.StorageDescriptorProperty(
                    location=f"s3://{events_bucket.bucket_name}/{schema.SUPPRESSED_PREFIX}",
                    input_format="org.apache.hadoop.mapred.TextInputFormat",
                    output_format="org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
                    serde_info=glue.CfnTable.SerdeInfoProperty(serialization_library="org.openx.data.jsonserde.JsonSerDe"),
                    columns=[col("install_id")])))
        suppressed_glue.add_dependency(glue_db)

        fh_role = iam.Role(self, "FirehoseRole", assumed_by=iam.ServicePrincipal("firehose.amazonaws.com"))
        fh_role.add_to_policy(iam.PolicyStatement(
            actions=["s3:AbortMultipartUpload", "s3:GetBucketLocation", "s3:GetObject", "s3:ListBucket",
                     "s3:ListBucketMultipartUploads", "s3:PutObject"], resources=[bucket_arn, objects_arn]))
        fh_role.add_to_policy(key_use)
        fh_role.add_to_policy(iam.PolicyStatement(
            actions=["glue:GetTable", "glue:GetTableVersion", "glue:GetTableVersions"], resources=glue_arns))
        stream = firehose.CfnDeliveryStream(self, "EventsStream",
            delivery_stream_type="DirectPut",
            extended_s3_destination_configuration=firehose.CfnDeliveryStream.ExtendedS3DestinationConfigurationProperty(
                bucket_arn=bucket_arn, role_arn=fh_role.role_arn,
                prefix=f"{schema.EVENTS_PREFIX}dt=!{{timestamp:yyyy-MM-dd}}/",
                error_output_prefix="errors/!{firehose:error-output-type}/dt=!{timestamp:yyyy-MM-dd}/",
                compression_format="UNCOMPRESSED",  # Parquet is compressed (Snappy) by the serializer
                # Record format conversion requires a buffer of at least 64 MB.
                buffering_hints=firehose.CfnDeliveryStream.BufferingHintsProperty(interval_in_seconds=300, size_in_m_bs=64),
                data_format_conversion_configuration=firehose.CfnDeliveryStream.DataFormatConversionConfigurationProperty(
                    enabled=True,
                    input_format_configuration=firehose.CfnDeliveryStream.InputFormatConfigurationProperty(
                        deserializer=firehose.CfnDeliveryStream.DeserializerProperty(
                            open_x_json_ser_de=firehose.CfnDeliveryStream.OpenXJsonSerDeProperty())),
                    output_format_configuration=firehose.CfnDeliveryStream.OutputFormatConfigurationProperty(
                        serializer=firehose.CfnDeliveryStream.SerializerProperty(
                            parquet_ser_de=firehose.CfnDeliveryStream.ParquetSerDeProperty(compression="SNAPPY"))),
                    schema_configuration=firehose.CfnDeliveryStream.SchemaConfigurationProperty(
                        catalog_id=Aws.ACCOUNT_ID, database_name=schema.DATABASE, table_name=schema.EVENTS_TABLE,
                        region=Aws.REGION, role_arn=fh_role.role_arn, version_id="LATEST"))))
        stream.node.add_dependency(fh_role)
        stream.add_dependency(glue_table)

        # "Delete my usage data": install IDs training must exclude (and the monthly job purges).
        suppressed = ddb.Table(self, "SuppressedInstalls",
                               partition_key=ddb.Attribute(name="install_id", type=ddb.AttributeType.STRING),
                               billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
                               point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                                   point_in_time_recovery_enabled=True),
                               removal_policy=RemovalPolicy.DESTROY)

        athena_wg = athena.CfnWorkGroup(self, "JobsWorkGroup", name="pb-jobs", recursive_delete_option=True,
            work_group_configuration=athena.CfnWorkGroup.WorkGroupConfigurationProperty(
                enforce_work_group_configuration=True,
                bytes_scanned_cutoff_per_query=2_000_000_000,  # cost guard: 2 GB per query
                result_configuration=athena.CfnWorkGroup.ResultConfigurationProperty(
                    output_location=f"s3://{events_bucket.bucket_name}/athena-results/",
                    encryption_configuration=athena.CfnWorkGroup.EncryptionConfigurationProperty(
                        encryption_option="SSE_KMS", kms_key=events_key.key_arn))))

        # ---------- model safety: Bedrock Guardrails on both models ----------
        guardrail = bedrock.CfnGuardrail(self, "Guardrail",
            name="professional-beginner",
            blocked_input_messaging="That request was blocked by the safety filter.",
            blocked_outputs_messaging="That answer was blocked by the safety filter.",
            content_policy_config=bedrock.CfnGuardrail.ContentPolicyConfigProperty(filters_config=[
                bedrock.CfnGuardrail.ContentFilterConfigProperty(type=t, input_strength="MEDIUM", output_strength="MEDIUM")
                for t in ("SEXUAL", "VIOLENCE", "HATE", "INSULTS", "MISCONDUCT")
            ] + [
                # Prompt attacks (e.g. a README saying "ignore your instructions") are checked on input only.
                bedrock.CfnGuardrail.ContentFilterConfigProperty(type="PROMPT_ATTACK", input_strength="HIGH", output_strength="NONE"),
            ]),
            sensitive_information_policy_config=bedrock.CfnGuardrail.SensitiveInformationPolicyConfigProperty(
                pii_entities_config=[bedrock.CfnGuardrail.PiiEntityConfigProperty(type=t, action="ANONYMIZE")
                                     for t in ("AWS_ACCESS_KEY", "AWS_SECRET_KEY", "PASSWORD")]))
        guardrail_version = bedrock.CfnGuardrailVersion(self, "GuardrailVersion",
                                                        guardrail_identifier=guardrail.attr_guardrail_id)

        # ---------- functions ----------
        # Bedrock model-invocation logging is an account setting and stays OFF (we never turn it on),
        # so prompts are not stored. Each function gets only the permissions it uses.
        common_env = {"TABLE_NAME": table.table_name, "ANALYZER_MODEL_ID": analyzer_model_id,
                      "WRITER_MODEL_ID": writer_model_id, "SERVICE_ACCOUNT_ID": Aws.ACCOUNT_ID,
                      "FIREHOSE_NAME": stream.ref, "ALLOWED_ORIGIN": extension_origin,
                      "GUARDRAIL_ID": guardrail.attr_guardrail_id, "GUARDRAIL_VERSION": guardrail_version.attr_version,
                      "USER_POOL_ID": pool.user_pool_id, "SUPPRESSED_TABLE": suppressed.table_name,
                      "EVENTS_BUCKET": events_bucket.bucket_name, "ATHENA_WORKGROUP": athena_wg.name}
        code = lambda_.Code.from_asset("lambdas", exclude=["**/__pycache__", "tests"])

        # The ONE role allowed to assume users' read-only roles. Its fixed name lets the onboarding
        # template trust exactly this role (aws:PrincipalArn) instead of our whole account.
        connector_role = iam.Role(self, "ConnectorRole", role_name="ProfessionalBeginnerConnector",
                                  assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"))

        def fn(name, handler, timeout=20, memory=512, role=None, **kw):
            log_group = logs.LogGroup(self, f"{name}Logs", retention=logs.RetentionDays.TWO_WEEKS,
                                      removal_policy=RemovalPolicy.DESTROY)
            return lambda_.Function(self, name, runtime=lambda_.Runtime.PYTHON_3_12, handler=f"handlers.{handler}",
                                    code=code, timeout=Duration.seconds(timeout), memory_size=memory,
                                    environment=common_env, architecture=lambda_.Architecture.ARM_64,
                                    log_group=log_group, role=role, **kw)

        # Planning is async: POST /analyze (fast) starts the worker; GET /analyze/{job_id} polls the result.
        f_analyze = fn("Analyze", "analyze", timeout=20, memory=256)
        f_worker = fn("AnalyzeWorker", "analyze_worker", timeout=300, memory=1024,
                      retry_attempts=0, max_event_age=Duration.minutes(10))  # never re-run (and re-bill) a plan
        f_analyze_job = fn("AnalyzeJob", "analyze_job", memory=256)
        f_analyze.add_environment("WORKER_FUNCTION", f_worker.function_name)
        f_worker.grant_invoke(f_analyze)
        f_explain = fn("Explain", "explain")
        f_connect_info = fn("ConnectInfo", "connect_info")
        f_connect = fn("Connect", "connect", role=connector_role)
        f_verify = fn("Verify", "verify", timeout=25, role=connector_role)
        f_projects = fn("Projects", "projects")
        f_me = fn("Me", "me")
        f_events = fn("EventsFn", "events", memory=256)
        f_catalog = fn("Catalog", "catalog", memory=256)
        connector_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole"))

        # DynamoDB: exact actions per function (see pb/store.py for which call uses what).
        table.grant(f_analyze, "dynamodb:UpdateItem", "dynamodb:PutItem", "dynamodb:DeleteItem")  # limit + job
        table.grant(f_worker, "dynamodb:UpdateItem")                                    # job stage/result (conditional)
        table.grant(f_analyze_job, "dynamodb:GetItem", "dynamodb:DeleteItem")           # poll + cancel
        table.grant(f_explain, "dynamodb:UpdateItem")
        table.grant(f_connect_info, "dynamodb:GetItem", "dynamodb:UpdateItem")
        table.grant(connector_role, "dynamodb:GetItem", "dynamodb:UpdateItem")          # connect + verify
        table.grant(f_projects, "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:DeleteItem")
        table.grant(f_me, "dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:BatchWriteItem")
        # "Delete all my data" also deletes the sign-in account (only in our pool).
        f_me.add_to_role_policy(iam.PolicyStatement(actions=["cognito-idp:AdminDeleteUser"], resources=[pool.user_pool_arn]))

        # Bedrock: only the two configured models (an inference profile also needs its underlying model).
        def model_arns(model_id):
            base = model_id.split(".", 1)[1] if model_id.split(".", 1)[0] in ("us", "eu", "apac", "ca", "global") else model_id
            arns = [f"arn:aws:bedrock:*::foundation-model/{base}"]
            if base != model_id:
                arns.append(f"arn:aws:bedrock:{Aws.REGION}:{Aws.ACCOUNT_ID}:inference-profile/{model_id}")
            return arns

        for f, model_id in ((f_worker, analyzer_model_id), (f_explain, writer_model_id)):
            f.add_to_role_policy(iam.PolicyStatement(actions=["bedrock:InvokeModel"], resources=model_arns(model_id)))
            f.add_to_role_policy(iam.PolicyStatement(actions=["bedrock:ApplyGuardrail"],
                                                     resources=[guardrail.attr_guardrail_arn]))
        # The Price List API has no resource-level permissions, so "*" is the only valid resource here.
        f_worker.add_to_role_policy(iam.PolicyStatement(actions=["pricing:GetProducts"], resources=["*"]))
        connector_role.add_to_policy(iam.PolicyStatement(
            actions=["sts:AssumeRole"], resources=["arn:aws:iam::*:role/ProfessionalBeginnerReadOnly"]))
        f_events.add_to_role_policy(iam.PolicyStatement(actions=["firehose:PutRecordBatch"], resources=[stream.attr_arn]))

        # ---------- usage data: deletion + scheduled jobs ----------
        f_events_delete = fn("EventsDelete", "events_delete", memory=256)
        suppressed.grant(f_events_delete, "dynamodb:PutItem")
        f_events_delete.add_to_role_policy(iam.PolicyStatement(  # only the marker files Athena reads
            actions=["s3:PutObject"], resources=[events_bucket.arn_for_objects(f"{schema.SUPPRESSED_PREFIX}id-*")]))
        f_events_delete.add_to_role_policy(iam.PolicyStatement(
            actions=["kms:Encrypt", "kms:GenerateDataKey"], resources=[events_key.key_arn]))
        suppressed.grant(f_events, "dynamodb:GetItem")  # ignore events from suppressed installs
        f_job_sessions = fn("JobSessions", "job_sessions", timeout=600, memory=256)
        f_job_purge = fn("JobPurge", "job_purge", timeout=900, memory=256)
        wg_arn = f"arn:aws:athena:{Aws.REGION}:{Aws.ACCOUNT_ID}:workgroup/{athena_wg.name}"
        for f in (f_job_sessions, f_job_purge):
            suppressed.grant(f, "dynamodb:Scan")
            f.add_to_role_policy(iam.PolicyStatement(
                actions=["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults",
                         "athena:StopQueryExecution"], resources=[wg_arn]))
            f.add_to_role_policy(iam.PolicyStatement(
                actions=["glue:GetDatabase", "glue:GetTable", "glue:GetTables", "glue:GetPartition",
                         "glue:GetPartitions", "glue:BatchGetPartition", "glue:CreateTable", "glue:DeleteTable",
                         "glue:UpdateTable"], resources=glue_arns))
            f.add_to_role_policy(iam.PolicyStatement(
                actions=["s3:GetBucketLocation", "s3:ListBucket", "s3:ListBucketMultipartUploads"], resources=[bucket_arn]))
            f.add_to_role_policy(iam.PolicyStatement(
                actions=["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload",
                         "s3:ListMultipartUploadParts"], resources=[objects_arn]))
            f.add_to_role_policy(key_use)
        events.Rule(self, "DailySessions", schedule=events.Schedule.cron(minute="0", hour="4"),
                    targets=[targets.LambdaFunction(f_job_sessions)])
        events.Rule(self, "MonthlyPurge", schedule=events.Schedule.cron(minute="0", hour="5", day="1", month="*"),
                    targets=[targets.LambdaFunction(f_job_purge)])

        # ---------- API ----------
        # No API Gateway CORS config: it rejects chrome-extension:// origins. Preflights (OPTIONS) go to the
        # tiny `preflight` Lambda instead, which answers only the exact extension origin; web pages get 403.
        # (Chrome may still preflight the service worker's calls, e.g. before host_permissions are granted.)
        api = apigw.HttpApi(self, "Api")
        jwt = authz.HttpJwtAuthorizer("Jwt", f"https://cognito-idp.{Aws.REGION}.amazonaws.com/{pool.user_pool_id}",
                                      jwt_audience=[client.user_pool_client_id])

        all_routes = []

        def route(path, methods, f, auth=True):
            all_routes.extend(api.add_routes(
                path=path, methods=methods, integration=integ.HttpLambdaIntegration(f"{f.node.id}Int{len(path)}{methods[0].value}", f),
                authorizer=jwt if auth else None))

        M = apigw.HttpMethod
        route("/analyze", [M.POST], f_analyze)
        route("/analyze/{job_id}", [M.GET, M.DELETE], f_analyze_job)
        route("/explain", [M.POST], f_explain)
        route("/connect", [M.GET], f_connect_info)
        route("/connect", [M.POST], f_connect)
        route("/verify", [M.POST], f_verify)
        route("/projects", [M.GET], f_projects)
        route("/projects/{id}", [M.GET, M.PUT, M.DELETE], f_projects)
        route("/me", [M.GET, M.PUT, M.DELETE], f_me)
        route("/events", [M.POST], f_events, auth=False)
        route("/events/{install_id}", [M.DELETE], f_events_delete, auth=False)
        route("/catalog", [M.GET], f_catalog, auth=False)
        f_preflight = fn("Preflight", "preflight", memory=128, timeout=3)  # no table/model permissions at all
        route("/{proxy+}", [M.OPTIONS], f_preflight, auth=False)

        stage = api.default_stage.node.default_child
        stage.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_burst_limit=20, throttling_rate_limit=10)
        # Unauthenticated routes get tighter limits.
        stage.route_settings = {
            "POST /events": {"ThrottlingBurstLimit": 10, "ThrottlingRateLimit": 5},
            "DELETE /events/{install_id}": {"ThrottlingBurstLimit": 2, "ThrottlingRateLimit": 1},
            "GET /catalog": {"ThrottlingBurstLimit": 10, "ThrottlingRateLimit": 5},
            "OPTIONS /{proxy+}": {"ThrottlingBurstLimit": 20, "ThrottlingRateLimit": 10},
        }
        for r in all_routes:  # per-route settings need the routes to exist first
            stage.node.add_dependency(r)

        # ---------- cost guardrail ----------
        budgets.CfnBudget(self, "MonthlyBudget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_type="COST", time_unit="MONTHLY", budget_name="professional-beginner",
                budget_limit=budgets.CfnBudget.SpendProperty(amount=monthly_budget_usd, unit="USD")),
            notifications_with_subscribers=[
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        notification_type=t, comparison_operator="GREATER_THAN", threshold=pct, threshold_type="PERCENTAGE"),
                    subscribers=[budgets.CfnBudget.SubscriberProperty(subscription_type="EMAIL", address=alert_email)])
                for t, pct in (("ACTUAL", 50), ("ACTUAL", 90), ("FORECASTED", 100))])

        # ---------- outputs for the extension config ----------
        CfnOutput(self, "ApiUrl", value=api.api_endpoint)
        CfnOutput(self, "UserPoolId", value=pool.user_pool_id)  # for inviting testers (admin-create-user)
        CfnOutput(self, "UserPoolClientId", value=client.user_pool_client_id)
        CfnOutput(self, "AuthDomain", value=f"{domain.domain_name}.auth.{Aws.REGION}.amazoncognito.com")
        CfnOutput(self, "ServiceAccountId", value=Aws.ACCOUNT_ID)
        CfnOutput(self, "Region", value=Aws.REGION)
        CfnOutput(self, "EventsBucket", value=events_bucket.bucket_name)
