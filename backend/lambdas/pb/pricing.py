"""Monthly price estimates.

EC2 and RDS (the big costs) come live from the AWS Price List API. Everything
else uses a small built-in table of typical small-project costs. Every number
the user sees is labelled an estimate.
"""
import json
import functools

import boto3

HOURS = 730
LOCATIONS = {
    "ca-central-1": "Canada (Central)", "us-east-1": "US East (N. Virginia)", "us-east-2": "US East (Ohio)",
    "us-west-2": "US West (Oregon)", "eu-west-1": "EU (Ireland)", "eu-central-1": "EU (Frankfurt)",
    "ap-south-1": "Asia Pacific (Mumbai)",
}

# Typical monthly cost for a small project (USD). Update as prices change.
TABLE = {
    "vpc": 0, "security_group": 0, "budget": 0, "cloudwatch_alarm": 0.10, "s3_bucket": 1,
    "nat_gateway": 35, "alb": 20, "cognito": 0, "api_gateway": 1, "lambda": 0, "dynamodb": 1,
    "secrets_manager": 0.40, "cloudfront": 1, "route53": 0.50, "waf": 6, "xray": 0, "glue": 5,
    "athena": 1, "bedrock": 5, "sagemaker": 30,
    "sns_topic": 0, "sqs_queue": 0, "ecr": 1, "ecs_fargate": 10, "acm_certificate": 0, "elasticache": 12,
    "iam_role": 0,
}


@functools.lru_cache(maxsize=1)
def _client():
    return boto3.client("pricing", region_name="us-east-1")


def _on_demand_hourly(products: list[str]) -> float | None:
    for p in products:
        data = json.loads(p)
        for term in data.get("terms", {}).get("OnDemand", {}).values():
            for dim in term.get("priceDimensions", {}).values():
                usd = float(dim.get("pricePerUnit", {}).get("USD", 0))
                if usd > 0:
                    return usd
    return None


@functools.lru_cache(maxsize=128)
def ec2_monthly(instance_type: str, region: str) -> float | None:
    resp = _client().get_products(ServiceCode="AmazonEC2", MaxResults=5, Filters=[
        {"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in {
            "instanceType": instance_type, "location": LOCATIONS.get(region, LOCATIONS["ca-central-1"]),
            "operatingSystem": "Linux", "tenancy": "Shared", "preInstalledSw": "NA", "capacitystatus": "Used",
        }.items()])
    h = _on_demand_hourly(resp.get("PriceList", []))
    return round(h * HOURS, 2) if h else None


@functools.lru_cache(maxsize=128)
def rds_monthly(instance_class: str, engine: str, region: str) -> float | None:
    engine_name = {"postgres": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB"}.get(engine, "PostgreSQL")
    resp = _client().get_products(ServiceCode="AmazonRDS", MaxResults=5, Filters=[
        {"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in {
            "instanceType": instance_class, "location": LOCATIONS.get(region, LOCATIONS["ca-central-1"]),
            "databaseEngine": engine_name, "deploymentOption": "Single-AZ",
        }.items()])
    h = _on_demand_hourly(resp.get("PriceList", []))
    return round(h * HOURS + 2.5, 2) if h else None  # + ~20 GB gp3 storage


def estimate(service: str, size: str = "", engine: str = "postgres", region: str = "ca-central-1") -> dict:
    """Tool used by the model. Never raises: falls back to the table."""
    try:
        if service == "ec2" and size:
            v = ec2_monthly(size, region)
            if v is not None:
                return {"service": service, "size": size, "monthly_usd": v, "source": "AWS Price List API"}
        if service == "rds" and size:
            v = rds_monthly(size, engine, region)
            if v is not None:
                return {"service": service, "size": size, "monthly_usd": v, "source": "AWS Price List API"}
    except Exception:
        pass
    fallback = {"ec2": 9, "rds": 15}.get(service, TABLE.get(service))
    return {"service": service, "size": size, "monthly_usd": fallback,
            "source": "typical small-project estimate" if fallback is not None else "unknown"}
