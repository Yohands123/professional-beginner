"""Checks for the services in catalog_more.py. Same rules as checks.py: settings only, never data,
secret values or environment variables, and never raw API payloads in results.

Lambda is checked without GetFunctionConfiguration/ListFunctions, because both return the
function's environment variables, which often hold secrets.
"""
from __future__ import annotations

import re

from .checks import CheckResult, ClientError, _err_code, check

_REGION = re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")


def _missing(e, *codes) -> bool:
    return _err_code(e) in codes


# ---------- Lambda ----------

@check
def lambda_exists(clients, p):
    try:
        clients("lambda").get_function_concurrency(FunctionName=p["name"])  # no code, no env vars
    except ClientError as e:
        if _missing(e, "ResourceNotFoundException"):
            return CheckResult("lambda_exists", False, f"No function named {p['name']} yet.", "Create it with that name.")
        raise
    return CheckResult("lambda_exists", True, f"Found function {p['name']}.")


@check
def lambda_url_not_open(clients, p):
    try:
        cfg = clients("lambda").get_function_url_config(FunctionName=p["name"])
    except ClientError as e:
        if _missing(e, "ResourceNotFoundException"):
            return CheckResult("lambda_url_not_open", True, "No public function URL; it's reached through your API.",
                               level="advice")
        raise
    if cfg.get("AuthType") == "NONE":
        return CheckResult("lambda_url_not_open", False, "The function URL lets anyone on the internet call it.",
                           "Configuration → Function URL → Auth type: AWS_IAM, or remove the URL and use API Gateway.",
                           level="advice")
    return CheckResult("lambda_url_not_open", True, "The function URL requires signed requests.", level="advice")


# ---------- API Gateway (HTTP API) ----------

def _api(apigw, name):
    for page in apigw.get_paginator("get_apis").paginate():
        for a in page.get("Items", []):
            if a.get("Name") == name:
                return a
    return None


@check
def api_exists(clients, p):
    a = _api(clients("apigatewayv2"), p["name"])
    if a:
        return CheckResult("api_exists", True, f"Found API {p['name']} ({a.get('ProtocolType')}).")
    return CheckResult("api_exists", False, f"No API named {p['name']} yet.", "Create an HTTP API with that name.")


@check
def api_throttled(clients, p):
    apigw = clients("apigatewayv2")
    a = _api(apigw, p["name"])
    if not a:
        return CheckResult("api_throttled", None, "Waiting for the API.", level="advice")
    for st in apigw.get_stages(ApiId=a["ApiId"]).get("Items", []):
        s = st.get("DefaultRouteSettings") or {}
        if s.get("ThrottlingRateLimit") and s.get("ThrottlingBurstLimit"):
            return CheckResult("api_throttled", True, f"Throttled at {s['ThrottlingRateLimit']:g} requests/second.",
                               level="advice")
    return CheckResult("api_throttled", False, "No throttling, so a flood of requests could run up your bill.",
                       "Protect → Throttling → set a rate (e.g. 50/s) and burst (e.g. 100).", level="advice")


@check
def api_routes_need_auth(clients, p):
    apigw = clients("apigatewayv2")
    a = _api(apigw, p["name"])
    if not a:
        return CheckResult("api_routes_need_auth", None, "Waiting for the API.", level="advice")
    routes = apigw.get_routes(ApiId=a["ApiId"]).get("Items", [])
    open_ = [r["RouteKey"] for r in routes
             if r.get("AuthorizationType", "NONE") == "NONE" and not r.get("RouteKey", "").startswith("OPTIONS")]
    if not routes:
        return CheckResult("api_routes_need_auth", None, "No routes yet.", level="advice")
    if open_:
        return CheckResult("api_routes_need_auth", False, f"{len(open_)} route(s) work without sign-in.",
                           "Fine for public pages. For user data, add a JWT authorizer (Cognito) under Authorization.",
                           level="advice")
    return CheckResult("api_routes_need_auth", True, "Every route needs sign-in.", level="advice")


# ---------- DynamoDB ----------

def _table(ddb, name):
    try:
        return ddb.describe_table(TableName=name)["Table"]
    except ClientError as e:
        if _missing(e, "ResourceNotFoundException"):
            return None
        raise


@check
def ddb_table_exists(clients, p):
    t = _table(clients("dynamodb"), p["name"])
    if t:
        return CheckResult("ddb_table_exists", True, f"Table {p['name']} is {t.get('TableStatus', '').lower()}.")
    return CheckResult("ddb_table_exists", False, f"No table named {p['name']} yet.", "Create it with that name.")


@check
def ddb_on_demand(clients, p):
    t = _table(clients("dynamodb"), p["name"])
    if not t:
        return CheckResult("ddb_on_demand", None, "Waiting for the table.", level="advice")
    if (t.get("BillingModeSummary") or {}).get("BillingMode") == "PAY_PER_REQUEST":
        return CheckResult("ddb_on_demand", True, "On-demand: you pay only for reads and writes.", level="advice")
    return CheckResult("ddb_on_demand", False, "Provisioned capacity: you pay for it even when idle.",
                       "Fine if you meant it. Otherwise Edit capacity → On-demand.", level="advice")


@check
def ddb_pitr(clients, p):
    ddb = clients("dynamodb")
    if not _table(ddb, p["name"]):
        return CheckResult("ddb_pitr", None, "Waiting for the table.", level="advice")
    d = ddb.describe_continuous_backups(TableName=p["name"])["ContinuousBackupsDescription"]
    if (d.get("PointInTimeRecoveryDescription") or {}).get("PointInTimeRecoveryStatus") == "ENABLED":
        return CheckResult("ddb_pitr", True, "Point-in-time recovery is on (35 days).", level="advice")
    return CheckResult("ddb_pitr", False, "No point-in-time recovery, so a bad write can't be undone.",
                       "Backups → Point-in-time recovery → Edit → turn on.", level="advice")


# ---------- Cognito ----------

def _pools(idp):
    return idp.list_user_pools(MaxResults=20).get("UserPools", [])


@check
def cognito_pool_exists(clients, p):
    pools = _pools(clients("cognito-idp"))
    if pools:
        return CheckResult("cognito_pool_exists", True, f"{len(pools)} user pool(s) found.")
    return CheckResult("cognito_pool_exists", False, "No user pool yet.", "Create the user directory.")


@check
def cognito_mfa_on(clients, p):
    idp = clients("cognito-idp")
    pools = _pools(idp)
    if not pools:
        return CheckResult("cognito_mfa_on", None, "Waiting for the user pool.", level="advice")
    newest = max(pools, key=lambda x: str(x.get("CreationDate", "")))
    mfa = idp.describe_user_pool(UserPoolId=newest["Id"])["UserPool"].get("MfaConfiguration", "OFF")
    if mfa in {"ON", "OPTIONAL"}:
        return CheckResult("cognito_mfa_on", True, f"MFA is {mfa.lower()}.", level="advice")
    return CheckResult("cognito_mfa_on", False, "MFA is off, so a leaked password is enough to get in.",
                       "Sign-in → Multi-factor authentication → Edit → Optional or Required, with an authenticator app.",
                       level="advice")


# ---------- Secrets Manager (metadata only; reading values is denied by the role) ----------

@check
def secret_exists(clients, p):
    sm = clients("secretsmanager")
    found = sm.list_secrets(Filters=[{"Key": "name", "Values": [p["name"]]}], MaxResults=10).get("SecretList", [])
    if any(s.get("Name") == p["name"] for s in found):
        return CheckResult("secret_exists", True, f"Secret {p['name']} is stored (I can't read its value).")
    return CheckResult("secret_exists", False, f"No secret named {p['name']} yet.", "Store it with that name.")


# ---------- SNS ----------

def _topic(sns, name):
    for page in sns.get_paginator("list_topics").paginate():
        for t in page.get("Topics", []):
            if t["TopicArn"].rsplit(":", 1)[-1] == name:
                return t["TopicArn"]
    return None


@check
def sns_topic_exists(clients, p):
    if _topic(clients("sns"), p["name"]):
        return CheckResult("sns_topic_exists", True, f"Found topic {p['name']}.")
    return CheckResult("sns_topic_exists", False, f"No topic named {p['name']} yet.", "Create it with that name.")


@check
def sns_has_subscriber(clients, p):
    sns = clients("sns")
    arn = _topic(sns, p["name"])
    if not arn:
        return CheckResult("sns_has_subscriber", None, "Waiting for the topic.", level="advice")
    subs = sns.list_subscriptions_by_topic(TopicArn=arn).get("Subscriptions", [])
    confirmed = [s for s in subs if s.get("SubscriptionArn", "").startswith("arn:")]  # count only; endpoints never returned
    if confirmed:
        return CheckResult("sns_has_subscriber", True, f"{len(confirmed)} confirmed subscriber(s).", level="advice")
    if subs:
        return CheckResult("sns_has_subscriber", False, "Subscription waiting for confirmation.",
                           "Click the link in the email from AWS Notifications.", level="advice")
    return CheckResult("sns_has_subscriber", False, "Nobody is subscribed, so alerts go nowhere.",
                       "Create subscription → Email.", level="advice")


# ---------- SQS (queue attributes only; reading messages is denied by the role) ----------

def _queue_attrs(sqs, name):
    try:
        url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
    except ClientError as e:
        if _missing(e, "AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"):
            return None
        raise
    return sqs.get_queue_attributes(QueueUrl=url, AttributeNames=[
        "SqsManagedSseEnabled", "KmsMasterKeyId", "RedrivePolicy"]).get("Attributes", {})


@check
def sqs_queue_exists(clients, p):
    if _queue_attrs(clients("sqs"), p["name"]) is not None:
        return CheckResult("sqs_queue_exists", True, f"Found queue {p['name']}.")
    return CheckResult("sqs_queue_exists", False, f"No queue named {p['name']} yet.", "Create it with that name.")


@check
def sqs_encrypted(clients, p):
    a = _queue_attrs(clients("sqs"), p["name"])
    if a is None:
        return CheckResult("sqs_encrypted", None, "Waiting for the queue.", level="advice")
    if a.get("SqsManagedSseEnabled") == "true" or a.get("KmsMasterKeyId"):
        return CheckResult("sqs_encrypted", True, "Messages are encrypted at rest.", level="advice")
    return CheckResult("sqs_encrypted", False, "Messages aren't encrypted at rest.",
                       "Edit → Encryption → Server-side encryption: Enabled.", level="advice")


@check
def sqs_has_dlq(clients, p):
    a = _queue_attrs(clients("sqs"), p["name"])
    if a is None:
        return CheckResult("sqs_has_dlq", None, "Waiting for the queue.", level="advice")
    if a.get("RedrivePolicy"):
        return CheckResult("sqs_has_dlq", True, "Failed messages go to a dead-letter queue.", level="advice")
    return CheckResult("sqs_has_dlq", False, "No dead-letter queue, so a job that keeps failing retries forever.",
                       "Create a second queue, then Edit → Dead-letter queue → Enabled.", level="advice")


# ---------- ECR / ECS ----------

def _repo(ecr, name):
    try:
        return ecr.describe_repositories(repositoryNames=[name])["repositories"][0]
    except ClientError as e:
        if _missing(e, "RepositoryNotFoundException"):
            return None
        raise


@check
def ecr_repo_exists(clients, p):
    if _repo(clients("ecr"), p["name"]):
        return CheckResult("ecr_repo_exists", True, f"Found repository {p['name']}.")
    return CheckResult("ecr_repo_exists", False, f"No repository named {p['name']} yet.", "Create it with that name.")


@check
def ecr_immutable(clients, p):
    r = _repo(clients("ecr"), p["name"])
    if not r:
        return CheckResult("ecr_immutable", None, "Waiting for the repository.", level="advice")
    if r.get("imageTagMutability", "").startswith("IMMUTABLE"):
        return CheckResult("ecr_immutable", True, "Tags are immutable.", level="advice")
    return CheckResult("ecr_immutable", False, "Tags can be overwritten, so 'v1' might not be what you tested.",
                       "Edit → Image tag mutability → Immutable.", level="advice")


def _cluster(ecs, name):
    cs = ecs.describe_clusters(clusters=[name]).get("clusters", [])
    return cs[0] if cs and cs[0].get("status") == "ACTIVE" else None


@check
def ecs_cluster_exists(clients, p):
    if _cluster(clients("ecs"), p["name"]):
        return CheckResult("ecs_cluster_exists", True, f"Cluster {p['name']} is active.")
    return CheckResult("ecs_cluster_exists", False, f"No cluster named {p['name']} yet.", "Create it with that name.")


@check
def ecs_service_running(clients, p):
    ecs = clients("ecs")
    if not _cluster(ecs, p["name"]):
        return CheckResult("ecs_service_running", None, "Waiting for the cluster.")
    arns = ecs.list_services(cluster=p["name"], maxResults=10).get("serviceArns", [])
    if not arns:
        return CheckResult("ecs_service_running", False, "No service in the cluster yet.", "Create a service.")
    svcs = ecs.describe_services(cluster=p["name"], services=arns).get("services", [])
    up = [s for s in svcs if s.get("runningCount", 0) > 0]
    if up:
        return CheckResult("ecs_service_running", True, f"{len(up)} service(s) running.")
    return CheckResult("ecs_service_running", False, "The service has no running tasks yet.",
                       "Wait a minute; if it stays at 0, open the service's Events tab for the reason.")


# ---------- Load balancer ----------

def _alb(elb, name):
    try:
        return elb.describe_load_balancers(Names=[name])["LoadBalancers"][0]
    except ClientError as e:
        if _missing(e, "LoadBalancerNotFound"):
            return None
        raise


@check
def alb_exists(clients, p):
    lb = _alb(clients("elbv2"), p["name"])
    if lb:
        return CheckResult("alb_exists", True, f"Load balancer {p['name']} is {lb['State']['Code']}.")
    return CheckResult("alb_exists", False, f"No load balancer named {p['name']} yet.", "Create it with that name.")


@check
def alb_two_azs(clients, p):
    lb = _alb(clients("elbv2"), p["name"])
    if not lb:
        return CheckResult("alb_two_azs", None, "Waiting for the load balancer.")
    n = len(lb.get("AvailabilityZones", []))
    if n >= 2:
        return CheckResult("alb_two_azs", True, f"Spread across {n} Availability Zones.")
    return CheckResult("alb_two_azs", False, "Only one Availability Zone.", "Edit subnets → add a second zone.")


@check
def alb_https(clients, p):
    elb = clients("elbv2")
    lb = _alb(elb, p["name"])
    if not lb:
        return CheckResult("alb_https", None, "Waiting for the load balancer.", level="advice")
    ls = elb.describe_listeners(LoadBalancerArn=lb["LoadBalancerArn"]).get("Listeners", [])
    if any(listener.get("Protocol") == "HTTPS" for listener in ls):
        return CheckResult("alb_https", True, "HTTPS listener is on.", level="advice")
    return CheckResult("alb_https", False, "No HTTPS listener, so traffic isn't encrypted.",
                       "Add listener → HTTPS:443 with your ACM certificate.", level="advice")


# ---------- ACM / CloudFront / Route 53 ----------

@check
def acm_cert_issued(clients, p):
    region = p.get("cert_region") if _REGION.match(str(p.get("cert_region", ""))) else "us-east-1"
    acm = clients("acm", region=region)
    certs = acm.list_certificates(MaxItems=100).get("CertificateSummaryList", [])
    mine = [c for c in certs if c.get("DomainName") in {p["domain"], f"*.{p['domain']}"}]
    if any(c.get("Status") == "ISSUED" for c in mine):
        return CheckResult("acm_cert_issued", True, f"Certificate for {p['domain']} is issued.")
    if mine:
        return CheckResult("acm_cert_issued", False, f"Certificate for {p['domain']} is {mine[0].get('Status', '').lower()}.",
                           "Click 'Create records in Route 53' on the certificate, then wait a few minutes.")
    return CheckResult("acm_cert_issued", False, f"No certificate for {p['domain']} in {region} yet.",
                       "Request one. CloudFront needs it in us-east-1 (N. Virginia).")


def _dist(cf, bucket):
    for page in cf.get_paginator("list_distributions").paginate():
        for d in (page.get("DistributionList") or {}).get("Items", []):
            if any(o.get("DomainName", "").startswith(bucket) for o in d.get("Origins", {}).get("Items", [])):
                return d
    return None


@check
def cf_distribution_exists(clients, p):
    d = _dist(clients("cloudfront"), p["bucket"])
    if d:
        return CheckResult("cf_distribution_exists", True, f"Distribution {d['DomainName']} is {d['Status'].lower()}.")
    return CheckResult("cf_distribution_exists", False, f"No distribution in front of {p['bucket']} yet.",
                       "Create one with that origin.")


@check
def cf_https_only(clients, p):
    d = _dist(clients("cloudfront"), p["bucket"])
    if not d:
        return CheckResult("cf_https_only", None, "Waiting for the distribution.", level="advice")
    pol = (d.get("DefaultCacheBehavior") or {}).get("ViewerProtocolPolicy")
    if pol in {"redirect-to-https", "https-only"}:
        return CheckResult("cf_https_only", True, "Visitors always use HTTPS.", level="advice")
    return CheckResult("cf_https_only", False, "Plain HTTP is allowed.",
                       "Behaviors → Edit → Viewer protocol policy → Redirect HTTP to HTTPS.", level="advice")


def _zone(r53, domain):
    zs = r53.list_hosted_zones_by_name(DNSName=domain, MaxItems="1").get("HostedZones", [])
    return zs[0] if zs and zs[0]["Name"].rstrip(".") == domain.rstrip(".") else None


@check
def r53_zone_exists(clients, p):
    if _zone(clients("route53"), p["domain"]):
        return CheckResult("r53_zone_exists", True, f"Hosted zone for {p['domain']} exists.")
    return CheckResult("r53_zone_exists", False, f"No hosted zone for {p['domain']}.",
                       "Register or transfer the domain yourself first (that's a payment), then come back.")


@check
def r53_alias_record(clients, p):
    r53 = clients("route53")
    z = _zone(r53, p["domain"])
    if not z:
        return CheckResult("r53_alias_record", None, "Waiting for the hosted zone.")
    recs = r53.list_resource_record_sets(HostedZoneId=z["Id"], MaxItems="300").get("ResourceRecordSets", [])
    if any(r.get("AliasTarget") and r.get("Type") in {"A", "AAAA"} for r in recs):
        return CheckResult("r53_alias_record", True, f"{p['domain']} points at an AWS resource.")
    return CheckResult("r53_alias_record", False, "No alias record yet.", "Create record → A → Alias on → pick your target.")


# ---------- ElastiCache ----------

def _cache(ec, name):
    try:
        return ec.describe_replication_groups(ReplicationGroupId=name)["ReplicationGroups"][0]
    except ClientError as e:
        if not _missing(e, "ReplicationGroupNotFoundFault"):
            raise
    try:
        return ec.describe_serverless_caches(ServerlessCacheName=name)["ServerlessCaches"][0]
    except ClientError as e:
        if _missing(e, "ServerlessCacheNotFoundFault"):
            return None
        raise


@check
def cache_exists(clients, p):
    c = _cache(clients("elasticache"), p["name"])
    if c:
        return CheckResult("cache_exists", True, f"Cache {p['name']} is {str(c.get('Status', '')).lower()}.")
    return CheckResult("cache_exists", False, f"No cache named {p['name']} yet.", "Create it with that name.")


@check
def cache_in_transit_encrypted(clients, p):
    c = _cache(clients("elasticache"), p["name"])
    if not c:
        return CheckResult("cache_in_transit_encrypted", None, "Waiting for the cache.", level="advice")
    if c.get("TransitEncryptionEnabled") or "ServerlessCacheName" in c:  # serverless always encrypts
        return CheckResult("cache_in_transit_encrypted", True, "Traffic to the cache is encrypted.", level="advice")
    return CheckResult("cache_in_transit_encrypted", False, "Traffic to the cache isn't encrypted.",
                       "Modify → Encryption in transit → Enabled (use rediss:// in your app).", level="advice")


# ---------- IAM role (settings only; no policy documents are returned) ----------

_ADMIN = {"AdministratorAccess", "PowerUserAccess", "IAMFullAccess"}


@check
def iam_role_exists(clients, p):
    iam = clients("iam")
    try:
        iam.get_role(RoleName=p["name"])
    except ClientError as e:
        if _missing(e, "NoSuchEntity"):
            return CheckResult("iam_role_exists", False, f"No role named {p['name']} yet.", "Create it with that name.")
        raise
    return CheckResult("iam_role_exists", True, f"Found role {p['name']}.")


@check
def iam_role_not_admin(clients, p):
    iam = clients("iam")
    try:
        attached = iam.list_attached_role_policies(RoleName=p["name"]).get("AttachedPolicies", [])
    except ClientError as e:
        if _missing(e, "NoSuchEntity"):
            return CheckResult("iam_role_not_admin", None, "Waiting for the role.")
        raise
    bad = sorted({a["PolicyName"] for a in attached} & _ADMIN)
    if bad:
        return CheckResult("iam_role_not_admin", False, f"The role has {', '.join(bad)}: far more than an app needs.",
                           "Detach it and attach only the policy the plan names.")
    return CheckResult("iam_role_not_admin", True, f"{len(attached)} policy(ies), none admin-level.")

