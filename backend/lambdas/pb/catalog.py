"""Guided-step catalog.

The AI decides WHICH services a project needs. HOW each service is set up and
HOW it is checked comes from this hand-written catalog, so guidance and
verification are reviewed, deterministic and testable.

Each entry:
  title         human name
  console       console path (formatted with region) the extension sends you to
  url_match     regex the content script uses to know you are on the right page
  substeps      ordered UI hints: what to spotlight and what the card says
                target: {"text": [...], "label": [...]} matched against visible
                buttons / labels (never input values)
                fill (optional): what "Fill it for me" may type on this substep, e.g.
                {"field": {"label": [...]}, "kind": "text", "value": "{name}"}.
                Only fields listed here are ever filled. The extension's
                lib/fill-policy.js re-checks every entry; _check_fill() below
                rejects unsafe entries at import time as a second line.
  checks        names from checks.REGISTRY, with params pulled from the plan
  aws_handles / you_handle   one-line shared-responsibility split

Services not in this catalog are still allowed in a plan; they get AI-written
steps, no spotlight, and a manual "I did it" confirmation.
"""
import re

CATALOG = {
    "vpc": {
        "title": "VPC + subnets",
        "console": "https://{region}.console.aws.amazon.com/vpcconsole/home?region={region}#CreateVpc:",
        "url_match": r"vpcconsole/home.*#(CreateVpc|vpcs)",
        "aws_handles": "the network hardware",
        "you_handle": "which subnets are public or private",
        "pillar": "security",
        "substeps": [
            {"id": "vpc_and_more", "target": {"text": ["VPC and more"]},
             "fill": [{"field": {"label": ["Resources to create"]}, "kind": "radio", "value": "VPC and more"}],
             "beginner": "Pick 'VPC and more'. It builds the network, public and private subnets for you in one go.",
             "pro": "Choose 'VPC and more' (VPC + subnets + route tables)."},
            {"id": "name", "target": {"label": ["Name tag auto-generation", "Auto-generate"]},
             "fill": [{"field": {"label": ["Name tag auto-generation", "Auto-generate"]}, "kind": "text", "value": "{name}"}],
             "beginner": "Name it {name} so you can find it later.",
             "pro": "Name tag: {name}."},
            {"id": "nat", "target": {"label": ["NAT gateways"]},
             "fill": [{"field": {"label": ["NAT gateways ($)", "NAT gateways"]}, "kind": "radio", "value": "None"}],
             "beginner": "Set NAT gateways to None. A NAT gateway costs about $35/month even when idle.",
             "pro": "NAT gateways: None (cost)."},
            {"id": "create", "target": {"text": ["Create VPC"]},
             "beginner": "Click Create VPC. I'll check it the moment it exists.",
             "pro": "Create VPC."},
        ],
        "checks": [
            {"name": "vpc_exists", "params": ["name"], "level": "required"},
            {"name": "subnets_in_two_azs", "params": ["name"], "level": "required"},
            {"name": "no_nat_gateway", "params": ["name"], "level": "advice"},
        ],
        "cloudtrail_events": ["CreateVpc", "CreateSubnet", "CreateNatGateway"],
        "defaults": {"name": "pb-vpc"},
    },
    "security_group": {
        "title": "Security groups",
        "console": "https://{region}.console.aws.amazon.com/ec2/home?region={region}#CreateSecurityGroup:",
        "url_match": r"ec2/home.*#(CreateSecurityGroup|SecurityGroups)",
        "aws_handles": "running the firewall",
        "you_handle": "who is allowed through it",
        "pillar": "security",
        "substeps": [
            {"id": "name", "target": {"label": ["Security group name"]},
             "fill": [{"field": {"label": ["Security group name"]}, "kind": "text", "value": "{name}"},
                      {"field": {"label": ["Description"]}, "kind": "text", "value": "Web traffic for {name}"}],
             "beginner": "Name it {name}. A security group is a firewall for your server.",
             "pro": "Name: {name}, VPC: {vpc_name}."},
            {"id": "https", "target": {"text": ["Add rule"]},
             "beginner": "Add a rule: HTTPS, source Anywhere. That lets visitors reach your site.",
             "pro": "Inbound: 443/tcp from 0.0.0.0/0."},
            {"id": "ssh", "target": {"label": ["Source"]},
             "beginner": "If you add SSH, set its source to My IP. Otherwise anyone on the internet can try to log in.",
             "pro": "22/tcp: My IP (/32) only, or skip SSH and use Session Manager."},
            {"id": "create", "target": {"text": ["Create security group"]},
             "beginner": "Click Create security group.",
             "pro": "Create."},
        ],
        "checks": [
            {"name": "sg_exists", "params": ["name"], "level": "required"},
            {"name": "sg_ssh_not_open_to_world", "params": ["name"], "level": "advice"},
            {"name": "sg_allows_port_from_anywhere", "params": ["name", "web_port"], "level": "advice"},
        ],
        "cloudtrail_events": ["CreateSecurityGroup", "AuthorizeSecurityGroupIngress"],
        "defaults": {"name": "web-sg", "vpc_name": "pb-vpc", "web_port": 443},
    },
    "ec2": {
        "title": "EC2 server",
        "console": "https://{region}.console.aws.amazon.com/ec2/home?region={region}#LaunchInstances:",
        "url_match": r"ec2/home.*#(LaunchInstances|Instances)",
        "aws_handles": "the physical host and hypervisor",
        "you_handle": "OS patches, your app, and who can log in",
        "pillar": "cost",
        "substeps": [
            {"id": "name", "target": {"label": ["Name"]},
             "fill": [{"field": {"label": ["Name"]}, "kind": "text", "value": "{name}"}],
             "beginner": "Name your server {name}.",
             "pro": "Name: {name}."},
            {"id": "type", "target": {"label": ["Instance type"]},
             "fill": [{"field": {"label": ["Instance type"]}, "kind": "select", "value": "{instance_type}"}],
             "beginner": "Pick {instance_type}. It's small, cheap, and enough for your expected users.",
             "pro": "Instance type: {instance_type}."},
            {"id": "network", "target": {"text": ["Edit"], "label": ["Network settings"]},
             "beginner": "Under Network settings, choose 'Select existing security group' and pick {sg_name}.",
             "pro": "Network: {vpc_name}, existing SG {sg_name}."},
            {"id": "launch", "target": {"text": ["Launch instance"]},
             "beginner": "Click Launch instance.",
             "pro": "Launch."},
        ],
        "checks": [
            {"name": "ec2_running", "params": ["name"], "level": "required"},
            {"name": "ec2_uses_sg", "params": ["name", "sg_name"], "level": "required"},
            {"name": "ec2_type_is", "params": ["name", "instance_type"], "level": "advice"},
            {"name": "ec2_imdsv2", "params": ["name"], "level": "advice"},
        ],
        "cloudtrail_events": ["RunInstances"],
        "defaults": {"name": "web-server", "instance_type": "t3.micro", "sg_name": "web-sg", "vpc_name": "pb-vpc"},
    },
    "rds": {
        "title": "RDS database",
        "console": "https://{region}.console.aws.amazon.com/rds/home?region={region}#launch-dbinstance:",
        "url_match": r"rds/home.*#(launch-dbinstance|databases)",
        "aws_handles": "the database engine, patching and backups",
        "you_handle": "network access and who has the password",
        "pillar": "reliability",
        "substeps": [
            {"id": "engine", "target": {"text": ["{engine_label}"]},
             "fill": [{"field": {"label": ["Engine type", "Engine options"]}, "kind": "radio", "value": "{engine_label}"}],
             "beginner": "Choose {engine_label}. Your code needs this kind of database.",
             "pro": "Engine: {engine_label}."},
            {"id": "template", "target": {"text": ["Free tier", "Sandbox", "Dev/Test"]},
             "fill": [{"field": {"label": ["Templates"]}, "kind": "radio", "value": "Free tier"}],
             "beginner": "Pick the smallest template so you don't pay for a big database.",
             "pro": "Template: smallest available."},
            {"id": "secret", "target": {"label": ["Credentials management", "Manage master credentials in AWS Secrets Manager"]},
             "fill": [{"field": {"label": ["Manage master credentials in AWS Secrets Manager"]}, "kind": "checkbox", "value": "on"}],
             "beginner": "Let AWS keep the password in Secrets Manager. Never type it into this tool.",
             "pro": "Credentials: managed in Secrets Manager."},
            {"id": "public", "target": {"label": ["Public access"]},
             "fill": [{"field": {"label": ["Public access"]}, "kind": "radio", "value": "No"}],
             "beginner": "Set Public access to No. Your database should only talk to your server.",
             "pro": "Public access: No."},
            {"id": "sg", "target": {"label": ["VPC security group"]},
             "beginner": "Choose a security group that only allows your server ({sg_name}) in.",
             "pro": "SG: allow {port}/tcp from {sg_name} only."},
            {"id": "create", "target": {"text": ["Create database"]},
             "beginner": "Click Create database. It takes a few minutes; the beaker waits with you.",
             "pro": "Create."},
        ],
        "checks": [
            {"name": "rds_exists", "params": ["name", "engine"], "level": "required"},
            {"name": "rds_not_public", "params": ["name"], "level": "required"},
            {"name": "rds_encrypted", "params": ["name"], "level": "advice"},
            {"name": "rds_port_only_from_sg", "params": ["name", "sg_name", "port"], "level": "advice"},
        ],
        "cloudtrail_events": ["CreateDBInstance"],
        "defaults": {"name": "app-db", "engine": "postgres", "engine_label": "PostgreSQL", "sg_name": "web-sg", "port": 5432},
    },
    "cloudwatch_alarm": {
        "title": "CloudWatch alarms",
        "console": "https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}#alarmsV2:create",
        "url_match": r"cloudwatch/home.*#alarmsV2",
        "aws_handles": "collecting the metrics",
        "you_handle": "deciding what's worth an alert",
        "pillar": "operational",
        "substeps": [
            {"id": "metric", "target": {"text": ["Select metric"]},
             "beginner": "Pick EC2 → CPUUtilization for {instance_name}.",
             "pro": "Metric: AWS/EC2 CPUUtilization, {instance_name}."},
            {"id": "threshold", "target": {"label": ["than…", "Threshold"]},
             "hint": "This box appears after you pick a metric. Click Select metric first (step 1), then scroll to Conditions.",
             "fill": [{"field": {"label": ["than…", "Define the threshold value"]}, "kind": "text", "value": "80",
                       "name": "Threshold (%)"}],
             "beginner": "Alert when CPU is above 80%. That usually means trouble or a traffic spike.",
             "pro": "Threshold: > 80 for 2 datapoints."},
            {"id": "notify", "target": {"text": ["Create new topic"], "label": ["Send a notification to"]},
             "hint": "This is on the next page. Click Next at the bottom first.",
             "beginner": "Send it to a new topic with your email. You'll get a confirm email from AWS.",
             "pro": "SNS topic → your email."},
            {"id": "create", "target": {"text": ["Create alarm"]},
             "hint": "Click Next until you reach the Preview page, then look for Create alarm at the bottom.",
             "beginner": "Click Create alarm.", "pro": "Create."},
        ],
        "checks": [
            {"name": "alarm_exists", "params": ["metric", "namespace"], "level": "required"},
        ],
        "cloudtrail_events": ["PutMetricAlarm"],
        "defaults": {"metric": "CPUUtilization", "namespace": "AWS/EC2", "instance_name": "web-server"},
    },
    "s3_bucket": {
        "title": "S3 bucket",
        "console": "https://{region}.console.aws.amazon.com/s3/bucket/create?region={region}",
        "url_match": r"s3/bucket/create|s3/buckets",
        "aws_handles": "durability of the files",
        "you_handle": "who can read them",
        "pillar": "security",
        "substeps": [
            {"id": "name", "target": {"label": ["Bucket name"]},
             "fill": [{"field": {"label": ["Bucket name"]}, "kind": "text", "value": "{name}"}],
             "beginner": "Bucket names are global. Try {name} plus something unique.",
             "pro": "Name: {name}-<suffix>."},
            {"id": "block", "target": {"label": ["Block all public access"]},
             "fill": [{"field": {"label": ["Block all public access"]}, "kind": "checkbox", "value": "on"}],
             "beginner": "Keep 'Block all public access' ON. Files stay private unless your app shares them.",
             "pro": "Block Public Access: on."},
            {"id": "create", "target": {"text": ["Create bucket"]},
             "beginner": "Click Create bucket.", "pro": "Create."},
        ],
        "checks": [
            {"name": "s3_bucket_exists", "params": ["name"], "level": "required"},
            {"name": "s3_public_blocked", "params": ["name"], "level": "required"},
        ],
        "cloudtrail_events": ["CreateBucket", "PutPublicAccessBlock"],
        "defaults": {"name": "app-uploads"},
    },
    "budget": {
        "title": "Budget alarm",
        "console": "https://us-east-1.console.aws.amazon.com/costmanagement/home#/budgets/create",
        "url_match": r"costmanagement/home.*budgets",
        "aws_handles": "tracking your spend",
        "you_handle": "setting a limit you're comfortable with",
        "pillar": "cost",
        "substeps": [
            {"id": "template", "target": {"text": ["Monthly cost budget", "Zero spend budget"]},
             "beginner": "Pick 'Monthly cost budget'. AWS emails you before you overspend.",
             "pro": "Template: Monthly cost budget."},
            {"id": "amount", "target": {"label": ["Enter your budgeted amount"]},
             "fill": [{"field": {"label": ["Enter your budgeted amount ($)", "Enter your budgeted amount"]}, "kind": "text", "value": "{amount}"}],
             "beginner": "Set it to ${amount}. You can change it anytime.",
             "pro": "Amount: ${amount}."},
            {"id": "create", "target": {"text": ["Create budget"]},
             "beginner": "Click Create budget.", "pro": "Create."},
        ],
        "checks": [{"name": "budget_exists", "params": [], "level": "required"}],
        "cloudtrail_events": ["CreateBudget"],
        "defaults": {"amount": 20},
    },
}

from .catalog_more import MORE  # noqa: E402  serverless, containers, front end, data

CATALOG.update(MORE)

# Free-text AI steps are allowed for anything else, but capped.
MAX_CUSTOM_STEPS = 5

# Autofill guardrail for catalog data (mirrors the strictest parts of extension/lib/fill-policy.js).
FILL_KINDS = {"text", "textarea", "select", "radio", "checkbox", "toggle"}
_SECRET_LABEL = re.compile(r"(?i)pass(word|phrase|wd)?|secret|token|api[\s_-]?key|access[\s_-]?key|private[\s_-]?key|credential")
_SAFE_SWITCH = re.compile(r"(?i)secrets manager|block (all )?public access|encrypt")
_UNSAFE_VALUE = re.compile(r"(?i)0\.0\.0\.0/0|::/0|\banywhere\b|all traffic|0\s*-\s*65535|\"\*\"")


def _check_fill(catalog: dict) -> None:
    for sid, entry in catalog.items():
        for sub in entry["substeps"]:
            for f in sub.get("fill", []):
                labels = " ".join(f["field"]["label"])
                if f["kind"] not in FILL_KINDS:
                    raise ValueError(f"{sid}.{sub['id']}: fill kind {f['kind']!r} not allowed")
                if _UNSAFE_VALUE.search(str(f["value"])):
                    raise ValueError(f"{sid}.{sub['id']}: unsafe fill value")
                if _SECRET_LABEL.search(labels) and not (f["kind"] in {"checkbox", "toggle"} and _SAFE_SWITCH.search(labels)):
                    raise ValueError(f"{sid}.{sub['id']}: secret-looking field can't be filled")
                if any(re.fullmatch(r"(?i)public(ly)? access(ible)?", lb) for lb in f["field"]["label"]) \
                        and str(f["value"]).lower() not in {"no", "off", "false"}:
                    raise ValueError(f"{sid}.{sub['id']}: public access may only be set to No")
                if sub["id"] in {"create", "launch"}:
                    raise ValueError(f"{sid}.{sub['id']}: never fill the final step")


_check_fill(CATALOG)


def resolve_params(service_id: str, plan_params: dict | None) -> dict:
    """Catalog defaults overlaid with the plan's params (strings/numbers only)."""
    entry = CATALOG.get(service_id, {})
    out = dict(entry.get("defaults", {}))
    for k, v in (plan_params or {}).items():
        if isinstance(k, str) and isinstance(v, (str, int, float)) and len(str(v)) <= 80:
            out[k] = v
    return out


def public_catalog() -> dict:
    """What the extension needs (no check internals)."""
    return {
        sid: {
            "title": e["title"],
            "console": e["console"],
            "url_match": e["url_match"],
            "aws_handles": e["aws_handles"],
            "you_handle": e["you_handle"],
            "pillar": e["pillar"],
            "substeps": e["substeps"],
            "checks": e["checks"],
            "defaults": e.get("defaults", {}),
        }
        for sid, e in CATALOG.items()
    }
