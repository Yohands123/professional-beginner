"""Deterministic verification checks.

Every check is a plain function: (clients, params) -> CheckResult.
The AI never decides whether a step passed; these functions do.

`clients` is a callable: clients("ec2") -> boto3 client built from the
user's short-lived, read-only assumed-role session.

Privacy: checks only read resource *settings* (Describe*/Get*/List*). They
never read data, never read secret values, and never return raw API payloads.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone

try:
    from botocore.exceptions import ClientError
except ImportError:  # pragma: no cover
    class ClientError(Exception):
        response: dict = {}

WORLD = {"0.0.0.0/0", "::/0"}


@dataclass
class CheckResult:
    name: str
    ok: bool | None          # None = couldn't check (permissions / not created yet)
    detail: str
    fix: str = ""
    level: str = "required"  # "required" | "advice"

    def to_dict(self) -> dict:
        return asdict(self)


REGISTRY: dict = {}


def check(fn):
    REGISTRY[fn.__name__] = fn
    return fn


def _err_code(e) -> str:
    return getattr(e, "response", {}).get("Error", {}).get("Code", "")


# ---------- helpers ----------

def _vpc_by_name(ec2, name):
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "tag:Name", "Values": [name, f"{name}-vpc"]}])["Vpcs"]
    return vpcs[0] if vpcs else None


def _sg_by_name(ec2, name):
    sgs = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [name]}])["SecurityGroups"]
    return sgs[0] if sgs else None


def _instance_by_name(ec2, name):
    res = ec2.describe_instances(Filters=[
        {"Name": "tag:Name", "Values": [name]},
        {"Name": "instance-state-name", "Values": ["pending", "running"]},
    ])["Reservations"]
    for r in res:
        for i in r["Instances"]:
            return i
    return None


def _perm_covers_port(perm, port: int) -> bool:
    if perm.get("IpProtocol") == "-1":
        return True
    lo, hi = perm.get("FromPort"), perm.get("ToPort")
    return lo is not None and hi is not None and lo <= int(port) <= hi


def _perm_world(perm) -> bool:
    v4 = {r.get("CidrIp") for r in perm.get("IpRanges", [])}
    v6 = {r.get("CidrIpv6") for r in perm.get("Ipv6Ranges", [])}
    return bool((v4 | v6) & WORLD)


# ---------- VPC ----------

@check
def vpc_exists(clients, p):
    vpc = _vpc_by_name(clients("ec2"), p["name"])
    if vpc:
        return CheckResult("vpc_exists", True, f"Found VPC {p['name']} ({vpc['VpcId']}).")
    return CheckResult("vpc_exists", False, f"No VPC named {p['name']} yet.",
                       "Create it with 'VPC and more' and the name above.")


@check
def subnets_in_two_azs(clients, p):
    ec2 = clients("ec2")
    vpc = _vpc_by_name(ec2, p["name"])
    if not vpc:
        return CheckResult("subnets_in_two_azs", None, "Waiting for the VPC first.")
    subnets = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc["VpcId"]]}])["Subnets"]
    azs = {s["AvailabilityZone"] for s in subnets}
    if len(azs) >= 2:
        return CheckResult("subnets_in_two_azs", True, f"{len(subnets)} subnets across {len(azs)} Availability Zones.")
    return CheckResult("subnets_in_two_azs", False, "Subnets are in only one Availability Zone.",
                       "Use 2 Availability Zones so one data-centre failure doesn't take you down.")


@check
def no_nat_gateway(clients, p):
    ec2 = clients("ec2")
    vpc = _vpc_by_name(ec2, p["name"])
    if not vpc:
        return CheckResult("no_nat_gateway", None, "Waiting for the VPC first.", level="advice")
    nats = ec2.describe_nat_gateways(Filters=[
        {"Name": "vpc-id", "Values": [vpc["VpcId"]]},
        {"Name": "state", "Values": ["pending", "available"]},
    ])["NatGateways"]
    if not nats:
        return CheckResult("no_nat_gateway", True, "No NAT gateway, so no idle ~$35/month charge.", level="advice")
    return CheckResult("no_nat_gateway", False, f"{len(nats)} NAT gateway(s) running (~$35/month each, even idle).",
                       "Delete it unless private servers need outbound internet.", level="advice")


# ---------- Security groups ----------

@check
def sg_exists(clients, p):
    sg = _sg_by_name(clients("ec2"), p["name"])
    if sg:
        return CheckResult("sg_exists", True, f"Found security group {p['name']} ({sg['GroupId']}).")
    return CheckResult("sg_exists", False, f"No security group named {p['name']} yet.", "Create it with that exact name.")


@check
def sg_ssh_not_open_to_world(clients, p):
    sg = _sg_by_name(clients("ec2"), p["name"])
    if not sg:
        return CheckResult("sg_ssh_not_open_to_world", None, "Waiting for the security group.", level="advice")
    for perm in sg.get("IpPermissions", []):
        if _perm_covers_port(perm, 22) and _perm_world(perm):
            return CheckResult("sg_ssh_not_open_to_world", False,
                               "SSH (port 22) is open to the whole internet.",
                               "Change the SSH source to My IP, or remove SSH and use Session Manager.",
                               level="advice")
    return CheckResult("sg_ssh_not_open_to_world", True, "SSH is not open to the internet.", level="advice")


@check
def sg_allows_port_from_anywhere(clients, p):
    port = int(p.get("web_port", 443))
    sg = _sg_by_name(clients("ec2"), p["name"])
    if not sg:
        return CheckResult("sg_allows_port_from_anywhere", None, "Waiting for the security group.", level="advice")
    for perm in sg.get("IpPermissions", []):
        if _perm_covers_port(perm, port) and _perm_world(perm):
            return CheckResult("sg_allows_port_from_anywhere", True, f"Visitors can reach port {port}.", level="advice")
    return CheckResult("sg_allows_port_from_anywhere", False, f"Port {port} isn't open, so visitors can't reach your app.",
                       f"Add an inbound rule: port {port} from Anywhere.", level="advice")


# ---------- EC2 ----------

@check
def ec2_running(clients, p):
    i = _instance_by_name(clients("ec2"), p["name"])
    if i:
        return CheckResult("ec2_running", True, f"Server {p['name']} is {i['State']['Name']} ({i['InstanceType']}).")
    return CheckResult("ec2_running", False, f"No running server named {p['name']} yet.", "Launch it with that Name tag.")


@check
def ec2_uses_sg(clients, p):
    ec2 = clients("ec2")
    i = _instance_by_name(ec2, p["name"])
    if not i:
        return CheckResult("ec2_uses_sg", None, "Waiting for the server.")
    names = {g["GroupName"] for g in i.get("SecurityGroups", [])}
    if p["sg_name"] in names:
        return CheckResult("ec2_uses_sg", True, f"Server uses {p['sg_name']}.")
    return CheckResult("ec2_uses_sg", False, f"Server uses {', '.join(sorted(names)) or 'no group'}, not {p['sg_name']}.",
                       f"Actions → Security → Change security groups → add {p['sg_name']}.")


@check
def ec2_type_is(clients, p):
    i = _instance_by_name(clients("ec2"), p["name"])
    if not i:
        return CheckResult("ec2_type_is", None, "Waiting for the server.", level="advice")
    if i["InstanceType"] == p["instance_type"]:
        return CheckResult("ec2_type_is", True, f"Size {i['InstanceType']}, as planned.", level="advice")
    return CheckResult("ec2_type_is", False, f"Size is {i['InstanceType']}; the plan suggested {p['instance_type']}.",
                       "Fine if you meant it. A bigger size costs more each month.", level="advice")


@check
def ec2_imdsv2(clients, p):
    i = _instance_by_name(clients("ec2"), p["name"])
    if not i:
        return CheckResult("ec2_imdsv2", None, "Waiting for the server.", level="advice")
    if i.get("MetadataOptions", {}).get("HttpTokens") == "required":
        return CheckResult("ec2_imdsv2", True, "Instance metadata requires tokens (IMDSv2).", level="advice")
    return CheckResult("ec2_imdsv2", False, "Instance metadata doesn't require tokens (IMDSv1 allowed).",
                       "Actions → Instance settings → Modify instance metadata options → IMDSv2 Required.", level="advice")


# ---------- RDS ----------

def _db(rds, name):
    try:
        return rds.describe_db_instances(DBInstanceIdentifier=name)["DBInstances"][0]
    except ClientError as e:
        if _err_code(e) == "DBInstanceNotFound":
            return None
        raise


@check
def rds_exists(clients, p):
    db = _db(clients("rds"), p["name"])
    if not db:
        return CheckResult("rds_exists", False, f"No database named {p['name']} yet.", "Use that DB identifier.")
    if not db["Engine"].startswith(p.get("engine", "")):
        return CheckResult("rds_exists", False, f"Database engine is {db['Engine']}, expected {p['engine']}.",
                           "Your code expects the planned engine.")
    return CheckResult("rds_exists", True, f"Database {p['name']} is {db['DBInstanceStatus']}.")


@check
def rds_not_public(clients, p):
    db = _db(clients("rds"), p["name"])
    if not db:
        return CheckResult("rds_not_public", None, "Waiting for the database.")
    if db.get("PubliclyAccessible"):
        return CheckResult("rds_not_public", False, "Public access is ON. The database is reachable from the internet.",
                           "Modify → Connectivity → Public access: No.")
    return CheckResult("rds_not_public", True, "Database is private.")


@check
def rds_encrypted(clients, p):
    db = _db(clients("rds"), p["name"])
    if not db:
        return CheckResult("rds_encrypted", None, "Waiting for the database.", level="advice")
    if db.get("StorageEncrypted"):
        return CheckResult("rds_encrypted", True, "Storage is encrypted.", level="advice")
    return CheckResult("rds_encrypted", False, "Storage isn't encrypted.",
                       "Encryption must be chosen at creation: snapshot, then restore with encryption on.", level="advice")


@check
def rds_port_only_from_sg(clients, p):
    rds, ec2 = clients("rds"), clients("ec2")
    db = _db(rds, p["name"])
    if not db:
        return CheckResult("rds_port_only_from_sg", None, "Waiting for the database.", level="advice")
    web = _sg_by_name(ec2, p["sg_name"])
    ids = [g["VpcSecurityGroupId"] for g in db.get("VpcSecurityGroups", [])]
    if not ids:
        return CheckResult("rds_port_only_from_sg", None, "No security group on the database yet.", level="advice")
    groups = ec2.describe_security_groups(GroupIds=ids)["SecurityGroups"]
    port = int(p.get("port", 5432))
    allowed_from_web = False
    for g in groups:
        for perm in g.get("IpPermissions", []):
            if not _perm_covers_port(perm, port):
                continue
            if perm.get("IpRanges") or perm.get("Ipv6Ranges"):
                return CheckResult("rds_port_only_from_sg", False,
                                   f"Port {port} allows IP ranges, not just your server.",
                                   f"Replace IP-range rules with a rule allowing {port} from {p['sg_name']}.",
                                   level="advice")
            pairs = perm.get("UserIdGroupPairs", [])
            others = [pair for pair in pairs if not web or pair.get("GroupId") != web["GroupId"]]
            if others or perm.get("PrefixListIds"):
                return CheckResult("rds_port_only_from_sg", False,
                                   f"Port {port} allows other sources, not just your server.",
                                   f"Remove every rule on {port} except the one from {p['sg_name']}.",
                                   level="advice")
            if web and pairs:
                allowed_from_web = True
    if allowed_from_web:
        return CheckResult("rds_port_only_from_sg", True, f"Only {p['sg_name']} can reach port {port}.", level="advice")
    return CheckResult("rds_port_only_from_sg", False, f"Your server ({p['sg_name']}) can't reach port {port} yet.",
                       f"Add an inbound rule on the database's group: {port} from {p['sg_name']}.", level="advice")


# ---------- CloudWatch ----------

@check
def alarm_exists(clients, p):
    cw = clients("cloudwatch")
    pages = cw.get_paginator("describe_alarms").paginate(AlarmTypes=["MetricAlarm"])
    for page in pages:
        for a in page.get("MetricAlarms", []):
            if a.get("MetricName") == p["metric"] and a.get("Namespace") == p["namespace"]:
                return CheckResult("alarm_exists", True, f"Alarm '{a['AlarmName']}' watches {p['metric']}.")
    return CheckResult("alarm_exists", False, f"No alarm on {p['namespace']} {p['metric']} yet.", "Create the alarm.")


# ---------- S3 ----------

def _bucket(s3, prefix):
    for b in s3.list_buckets().get("Buckets", []):
        if b["Name"].startswith(prefix):
            return b["Name"]
    return None


@check
def s3_bucket_exists(clients, p):
    name = _bucket(clients("s3"), p["name"])
    if name:
        return CheckResult("s3_bucket_exists", True, f"Found bucket {name}.")
    return CheckResult("s3_bucket_exists", False, f"No bucket starting with {p['name']} yet.", "Create it.")


@check
def s3_public_blocked(clients, p):
    s3 = clients("s3")
    name = _bucket(s3, p["name"])
    if not name:
        return CheckResult("s3_public_blocked", None, "Waiting for the bucket.")
    try:
        cfg = s3.get_public_access_block(Bucket=name)["PublicAccessBlockConfiguration"]
    except ClientError as e:
        if _err_code(e) == "NoSuchPublicAccessBlockConfiguration":
            cfg = {}
        else:
            raise
    if cfg and all(cfg.values()):
        return CheckResult("s3_public_blocked", True, "Public access is blocked.")
    return CheckResult("s3_public_blocked", False, "Public access isn't fully blocked.",
                       "Permissions → Block public access → turn all four on.")


# ---------- Budgets ----------

@check
def budget_exists(clients, p):
    account = clients("sts").get_caller_identity()["Account"]
    budgets = clients("budgets", region="us-east-1").describe_budgets(AccountId=account).get("Budgets", [])
    if budgets:
        return CheckResult("budget_exists", True, f"{len(budgets)} budget(s) set.")
    return CheckResult("budget_exists", False, "No budget yet.", "Create a monthly cost budget.")


# ---------- runner ----------

def run_checks(clients, specs: list[dict], params: dict) -> list[dict]:
    """specs: [{"name", "level"}]. Unknown names are rejected, never executed."""
    results = []
    for spec in specs[:12]:
        fn = REGISTRY.get(spec.get("name"))
        if fn is None:
            results.append(CheckResult(str(spec.get("name"))[:40], None, "Unknown check.").to_dict())
            continue
        try:
            r = fn(clients, params)
        except ClientError as e:
            code = _err_code(e)
            msg = "Couldn't check: the read-only role lacks permission." if "AccessDenied" in code or code == "UnauthorizedOperation" \
                else f"Couldn't check right now ({code or 'error'})."
            r = CheckResult(fn.__name__, None, msg)
        except KeyError as e:
            r = CheckResult(fn.__name__, None, f"Missing plan setting: {e.args[0]}.")
        r.level = spec.get("level", r.level)
        results.append(r.to_dict())
    return results


def summarize(results: list[dict]) -> str:
    """'pass' if every required check passed, 'warn' if only advice failed, else 'pending'/'fail'."""
    required = [r for r in results if r["level"] == "required"]
    if any(r["ok"] is False for r in required):
        return "fail"
    if any(r["ok"] is None for r in required):
        return "pending"
    if any(r["ok"] is False for r in results if r["level"] == "advice"):
        return "warn"
    return "pass"


def cloudtrail_seen(clients, event_names: list[str], since: datetime) -> list[dict]:
    """Recent management events in the user's account (CloudTrail event history,
    on by default). Returns only event name, time and resource names, never the
    raw event, which can include request parameters."""
    ct = clients("cloudtrail")
    seen = []
    for name in event_names[:4]:
        resp = ct.lookup_events(
            LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": name}],
            StartTime=since, EndTime=datetime.now(timezone.utc), MaxResults=5,
        )
        for ev in resp.get("Events", []):
            seen.append({
                "event": ev["EventName"],
                "time": ev["EventTime"].isoformat() if hasattr(ev["EventTime"], "isoformat") else str(ev["EventTime"]),
                "resources": [r.get("ResourceName", "")[:80] for r in ev.get("Resources", [])][:3],
            })
    seen.sort(key=lambda e: e["time"], reverse=True)
    return seen[:10]


from . import checks_more  # noqa: E402,F401  registers the checks for catalog_more
