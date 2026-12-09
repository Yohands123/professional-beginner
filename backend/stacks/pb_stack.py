"""ProfessionalBeginner backend, as code.

Cognito (sign-in) -> HTTP API (JWT auth, throttling) -> Lambda -> Bedrock / DynamoDB / user's read-only role
Anonymous opt-in events -> Firehose -> S3 (dt= partitions) -> Glue table -> Athena
Budget alarm on this account so Bedrock usage can't surprise you.
"""
from aws_cdk import (
    Aws, CfnOutput, Duration, RemovalPolicy, Stack,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_authorizers as authz,
    aws_apigatewayv2_integrations as integ,
    aws_budgets as budgets,
    aws_cognito as cognito,
    aws_dynamodb as ddb,
    aws_glue as glue,
    aws_iam as iam,
    aws_kinesisfirehose as firehose,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
)
from constructs import Construct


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
        pool = cognito.UserPool(self, "Users",
                                self_sign_up_enabled=True,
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

        # ---------- telemetry pipeline (anonymous, opt-in) ----------
        events_bucket = s3.Bucket(self, "Events",
                                  encryption=s3.BucketEncryption.S3_MANAGED,
                                  block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                                  enforce_ssl=True,
                                  lifecycle_rules=[s3.LifecycleRule(expiration=Duration.days(365))],
                                  # No auto-delete helper Lambda (it needs wildcard S3 actions). The bucket is
                                  # kept on `cdk destroy`; README explains how to empty and delete it.
                                  removal_policy=RemovalPolicy.RETAIN)
        fh_role = iam.Role(self, "FirehoseRole", assumed_by=iam.ServicePrincipal("firehose.amazonaws.com"))
        events_bucket.grant_write(fh_role)
        stream = firehose.CfnDeliveryStream(self, "EventsStream",
            delivery_stream_type="DirectPut",
            extended_s3_destination_configuration=firehose.CfnDeliveryStream.ExtendedS3DestinationConfigurationProperty(
                bucket_arn=events_bucket.bucket_arn, role_arn=fh_role.role_arn,
                prefix="events/dt=!{timestamp:yyyy-MM-dd}/",
                error_output_prefix="errors/!{firehose:error-output-type}/dt=!{timestamp:yyyy-MM-dd}/",
                compression_format="GZIP",
                buffering_hints=firehose.CfnDeliveryStream.BufferingHintsProperty(interval_in_seconds=300, size_in_m_bs=5)))
        stream.node.add_dependency(fh_role)

        glue_db = glue.CfnDatabase(self, "EventsDb", catalog_id=Aws.ACCOUNT_ID,
                                   database_input=glue.CfnDatabase.DatabaseInputProperty(name="pb_events"))
        col = lambda n, t="string": glue.CfnTable.ColumnProperty(name=n, type=t)  # noqa: E731
        glue_table = glue.CfnTable(self, "EventsTable", catalog_id=Aws.ACCOUNT_ID, database_name="pb_events",
            table_input=glue.CfnTable.TableInputProperty(
                name="events", table_type="EXTERNAL_TABLE",
                parameters={"projection.enabled": "true", "projection.dt.type": "date",
                            "projection.dt.format": "yyyy-MM-dd", "projection.dt.range": "2026-01-01,NOW",
                            "storage.location.template": f"s3://{events_bucket.bucket_name}/events/dt=${{dt}}/"},
                partition_keys=[col("dt")],
                storage_descriptor=glue.CfnTable.StorageDescriptorProperty(
                    location=f"s3://{events_bucket.bucket_name}/events/",
                    input_format="org.apache.hadoop.mapred.TextInputFormat",
                    output_format="org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat",
                    serde_info=glue.CfnTable.SerdeInfoProperty(serialization_library="org.openx.data.jsonserde.JsonSerDe"),
                    columns=[col("type"), col("ts"), col("install_id"), col("mode"), col("region"), col("service_id"),
                             col("question_id"), col("answer_value"), col("check_name"), col("check_ok", "boolean"),
                             col("seconds", "int"), col("app_tags", "array<string>"),
                             col("plan_services", "array<string>"), col("final_services", "array<string>")])))
        glue_table.add_dependency(glue_db)

        # ---------- functions ----------
        common_env = {"TABLE_NAME": table.table_name, "ANALYZER_MODEL_ID": analyzer_model_id,
                      "WRITER_MODEL_ID": writer_model_id, "SERVICE_ACCOUNT_ID": Aws.ACCOUNT_ID,
                      "FIREHOSE_NAME": stream.ref, "ALLOWED_ORIGIN": extension_origin}
        code = lambda_.Code.from_asset("lambdas", exclude=["**/__pycache__", "tests"])

        def fn(name, handler, timeout=20, memory=512):
            f = lambda_.Function(self, name, runtime=lambda_.Runtime.PYTHON_3_12, handler=f"handlers.{handler}",
                                 code=code, timeout=Duration.seconds(timeout), memory_size=memory,
                                 environment=common_env, architecture=lambda_.Architecture.ARM_64,
                                 log_retention=logs.RetentionDays.TWO_WEEKS)
            return f

        f_analyze = fn("Analyze", "analyze", timeout=29, memory=1024)
        f_explain = fn("Explain", "explain")
        f_connect_info = fn("ConnectInfo", "connect_info")
        f_connect = fn("Connect", "connect")
        f_verify = fn("Verify", "verify", timeout=25)
        f_projects = fn("Projects", "projects")
        f_me = fn("Me", "me")
        f_events = fn("EventsFn", "events", memory=256)
        f_catalog = fn("Catalog", "catalog", memory=256)

        for f in (f_analyze, f_explain, f_connect_info, f_connect, f_verify, f_projects, f_me):
            table.grant_read_write_data(f)

        bedrock = iam.PolicyStatement(actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                                      resources=["arn:aws:bedrock:*::foundation-model/*",
                                                 f"arn:aws:bedrock:*:{Aws.ACCOUNT_ID}:inference-profile/*"])
        f_analyze.add_to_role_policy(bedrock)
        f_explain.add_to_role_policy(bedrock)
        f_analyze.add_to_role_policy(iam.PolicyStatement(actions=["pricing:GetProducts"], resources=["*"]))
        assume = iam.PolicyStatement(actions=["sts:AssumeRole"], resources=["arn:aws:iam::*:role/ProfessionalBeginnerReadOnly"])
        f_connect.add_to_role_policy(assume)
        f_verify.add_to_role_policy(assume)
        f_events.add_to_role_policy(iam.PolicyStatement(actions=["firehose:PutRecordBatch"], resources=[stream.attr_arn]))

        # ---------- API ----------
        api = apigw.HttpApi(self, "Api", cors_preflight=apigw.CorsPreflightOptions(
            allow_origins=[extension_origin], allow_headers=["authorization", "content-type"],
            allow_methods=[apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.POST, apigw.CorsHttpMethod.PUT,
                           apigw.CorsHttpMethod.DELETE], max_age=Duration.hours(1)))
        jwt = authz.HttpJwtAuthorizer("Jwt", f"https://cognito-idp.{Aws.REGION}.amazonaws.com/{pool.user_pool_id}",
                                      jwt_audience=[client.user_pool_client_id])

        def route(path, methods, f, auth=True):
            api.add_routes(path=path, methods=methods, integration=integ.HttpLambdaIntegration(f"{f.node.id}Int{len(path)}{methods[0].value}", f),
                           authorizer=jwt if auth else None)

        M = apigw.HttpMethod
        route("/analyze", [M.POST], f_analyze)
        route("/explain", [M.POST], f_explain)
        route("/connect", [M.GET], f_connect_info)
        route("/connect", [M.POST], f_connect)
        route("/verify", [M.POST], f_verify)
        route("/projects", [M.GET], f_projects)
        route("/projects/{id}", [M.GET, M.PUT, M.DELETE], f_projects)
        route("/me", [M.GET, M.PUT, M.DELETE], f_me)
        route("/events", [M.POST], f_events, auth=False)
        route("/catalog", [M.GET], f_catalog, auth=False)

        stage = api.default_stage.node.default_child
        stage.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_burst_limit=20, throttling_rate_limit=10)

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
        CfnOutput(self, "UserPoolClientId", value=client.user_pool_client_id)
        CfnOutput(self, "AuthDomain", value=f"{domain.domain_name}.auth.{Aws.REGION}.amazoncognito.com")
        CfnOutput(self, "ServiceAccountId", value=Aws.ACCOUNT_ID)
        CfnOutput(self, "Region", value=Aws.REGION)
        CfnOutput(self, "EventsBucket", value=events_bucket.bucket_name)
