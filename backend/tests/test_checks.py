from datetime import datetime, timezone

import pytest
from botocore.exceptions import ClientError

from pb import checks


class EC2:
    def __init__(self, *, vpcs=(), subnets=(), gateways=(), groups=(), instances=()):
        self.vpcs = vpcs
        self.subnets = subnets
        self.gateways = gateways
        self.groups = groups
        self.instances = instances

    def describe_vpcs(self, *, Filters):
        return {"Vpcs": self.vpcs}

    def describe_subnets(self, *, Filters):
        return {"Subnets": self.subnets}

    def describe_nat_gateways(self, *, Filters):
        return {"NatGateways": self.gateways}

    def describe_security_groups(self, *, Filters=None, GroupIds=None):
        if GroupIds is not None:
            return {"SecurityGroups": [g for g in self.groups if g["GroupId"] in GroupIds]}
        names = Filters[0]["Values"]
        return {"SecurityGroups": [g for g in self.groups if g["GroupName"] in names]}

    def describe_instances(self, *, Filters):
        return {"Reservations": [{"Instances": self.instances}]}


class RDS:
    def __init__(self, db=None):
        self.db = db

    def describe_db_instances(self, *, DBInstanceIdentifier):
        if self.db is None:
            raise ClientError({"Error": {"Code": "DBInstanceNotFound"}}, "DescribeDBInstances")
        return {"DBInstances": [self.db]}


class CloudWatch:
    def __init__(self, *pages):
        self.pages = pages

    def get_paginator(self, operation):
        assert operation == "describe_alarms"
        return self

    def paginate(self, *, AlarmTypes):
        assert AlarmTypes == ["MetricAlarm"]
        return iter(self.pages)


class S3:
    def __init__(self, *, exists=True, public_block=None):
        self.exists = exists
        self.public_block = public_block

    def list_buckets(self):
        return {"Buckets": [{"Name": "example-bucket"}] if self.exists else []}

    def get_public_access_block(self, *, Bucket):
        assert Bucket == "example-bucket"
        if self.public_block is None:
            raise ClientError(
                {"Error": {"Code": "NoSuchPublicAccessBlockConfiguration"}},
                "GetPublicAccessBlock",
            )
        return {"PublicAccessBlockConfiguration": self.public_block}


class STS:
    def get_caller_identity(self):
        return {"Account": "111111111111"}


class Budgets:
    def __init__(self, *budgets):
        self.budgets = budgets

    def describe_budgets(self, *, AccountId):
        assert AccountId == "111111111111"
        return {"Budgets": self.budgets}


class CloudTrail:
    def __init__(self, events):
        self.events = events
        self.requested = []

    def lookup_events(self, *, LookupAttributes, StartTime, EndTime, MaxResults):
        [lookup] = LookupAttributes
        assert lookup["AttributeKey"] == "EventName"
        assert StartTime < EndTime
        assert MaxResults == 5
        name = lookup["AttributeValue"]
        self.requested.append(name)
        return {"Events": self.events.get(name, [])}


VPC = {"VpcId": "vpc-example"}
AZ_ONE = {"AvailabilityZone": "us-east-1a"}
AZ_TWO = {"AvailabilityZone": "us-east-1b"}
WEB_GROUP = {"GroupId": "sg-web", "GroupName": "example"}
WORLD_SSH = {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
             "Ipv6Ranges": [{"CidrIpv6": "::/0"}]}
WORLD_HTTPS = {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443,
               "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}
DB_RULE = {"IpProtocol": "tcp", "FromPort": 5432, "ToPort": 5432,
           "UserIdGroupPairs": [{"GroupId": "sg-web"}]}
DB_GROUP = {"GroupId": "sg-db", "GroupName": "database", "IpPermissions": [DB_RULE]}
INSTANCE = {"State": {"Name": "running"}, "InstanceType": "t3.micro",
            "SecurityGroups": [WEB_GROUP], "MetadataOptions": {"HttpTokens": "required"}}
DATABASE = {"Engine": "postgres", "DBInstanceStatus": "available", "PubliclyAccessible": False,
            "StorageEncrypted": True, "VpcSecurityGroups": [{"VpcSecurityGroupId": "sg-db"}]}
ALARM = {"MetricName": "CPUUtilization", "Namespace": "AWS/EC2", "AlarmName": "example-cpu"}
PUBLIC_BLOCK = dict.fromkeys(
    ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"),
    True,
)
PARAMS = {"name": "example", "web_port": 443, "sg_name": "example", "instance_type": "t3.micro",
          "engine": "postgres", "port": 5432, "metric": "CPUUtilization", "namespace": "AWS/EC2"}


@pytest.mark.parametrize(("name", "clients", "expected"), [
    ("vpc_exists", {"ec2": EC2(vpcs=[VPC])}, True),
    ("vpc_exists", {"ec2": EC2()}, False),
    ("subnets_in_two_azs", {"ec2": EC2(vpcs=[VPC], subnets=[AZ_ONE, AZ_TWO])}, True),
    ("subnets_in_two_azs", {"ec2": EC2(vpcs=[VPC], subnets=[AZ_ONE, AZ_ONE])}, False),
    ("subnets_in_two_azs", {"ec2": EC2()}, None),
    ("no_nat_gateway", {"ec2": EC2(vpcs=[VPC])}, True),
    ("no_nat_gateway", {"ec2": EC2(vpcs=[VPC], gateways=[{"NatGatewayId": "nat-example"}])}, False),
    ("no_nat_gateway", {"ec2": EC2()}, None),
    ("sg_exists", {"ec2": EC2(groups=[WEB_GROUP])}, True),
    ("sg_exists", {"ec2": EC2()}, False),
    ("sg_ssh_not_open_to_world", {"ec2": EC2(groups=[WEB_GROUP])}, True),
    ("sg_ssh_not_open_to_world", {"ec2": EC2(groups=[dict(WEB_GROUP, IpPermissions=[WORLD_SSH])])}, False),
    ("sg_ssh_not_open_to_world", {"ec2": EC2()}, None),
    ("sg_allows_port_from_anywhere", {"ec2": EC2(groups=[dict(WEB_GROUP, IpPermissions=[WORLD_HTTPS])])}, True),
    ("sg_allows_port_from_anywhere", {"ec2": EC2(groups=[WEB_GROUP])}, False),
    ("sg_allows_port_from_anywhere", {"ec2": EC2()}, None),
    ("ec2_running", {"ec2": EC2(instances=[INSTANCE])}, True),
    ("ec2_running", {"ec2": EC2()}, False),
    ("ec2_uses_sg", {"ec2": EC2(instances=[INSTANCE])}, True),
    ("ec2_uses_sg", {"ec2": EC2(instances=[dict(INSTANCE, SecurityGroups=[])])}, False),
    ("ec2_uses_sg", {"ec2": EC2()}, None),
    ("ec2_type_is", {"ec2": EC2(instances=[INSTANCE])}, True),
    ("ec2_type_is", {"ec2": EC2(instances=[dict(INSTANCE, InstanceType="t3.large")])}, False),
    ("ec2_type_is", {"ec2": EC2()}, None),
    ("ec2_imdsv2", {"ec2": EC2(instances=[INSTANCE])}, True),
    ("ec2_imdsv2", {"ec2": EC2(instances=[dict(INSTANCE, MetadataOptions={"HttpTokens": "optional"})])}, False),
    ("ec2_imdsv2", {"ec2": EC2()}, None),
    ("rds_exists", {"rds": RDS(DATABASE)}, True),
    ("rds_exists", {"rds": RDS(dict(DATABASE, Engine="mysql"))}, False),
    ("rds_exists", {"rds": RDS()}, False),
    ("rds_not_public", {"rds": RDS(DATABASE)}, True),
    ("rds_not_public", {"rds": RDS(dict(DATABASE, PubliclyAccessible=True))}, False),
    ("rds_not_public", {"rds": RDS()}, None),
    ("rds_encrypted", {"rds": RDS(DATABASE)}, True),
    ("rds_encrypted", {"rds": RDS(dict(DATABASE, StorageEncrypted=False))}, False),
    ("rds_encrypted", {"rds": RDS()}, None),
    ("rds_port_only_from_sg", {"rds": RDS(DATABASE), "ec2": EC2(groups=[WEB_GROUP, DB_GROUP])}, True),
    ("rds_port_only_from_sg", {"rds": RDS(DATABASE), "ec2": EC2(groups=[WEB_GROUP])}, False),
    ("rds_port_only_from_sg", {"rds": RDS(), "ec2": EC2()}, None),
    ("rds_port_only_from_sg", {"rds": RDS(dict(DATABASE, VpcSecurityGroups=[])), "ec2": EC2()}, None),
    ("alarm_exists", {"cloudwatch": CloudWatch({}, {"MetricAlarms": [ALARM]})}, True),
    ("alarm_exists", {"cloudwatch": CloudWatch({"MetricAlarms": [dict(ALARM, Namespace="AWS/RDS")]})}, False),
    ("s3_bucket_exists", {"s3": S3()}, True),
    ("s3_bucket_exists", {"s3": S3(exists=False)}, False),
    ("s3_public_blocked", {"s3": S3(public_block=PUBLIC_BLOCK)}, True),
    ("s3_public_blocked", {"s3": S3(public_block=dict(PUBLIC_BLOCK, BlockPublicPolicy=False))}, False),
    ("s3_public_blocked", {"s3": S3()}, False),
    ("s3_public_blocked", {"s3": S3(exists=False)}, None),
    ("budget_exists", {"sts": STS(), "budgets": Budgets({"BudgetName": "monthly"})}, True),
    ("budget_exists", {"sts": STS(), "budgets": Budgets()}, False),
])
def test_check(name, clients, expected):
    def client(service, *, region=None):
        if service == "budgets":
            assert region == "us-east-1"
        return clients[service]

    [result] = checks.run_checks(client, [{"name": name}], PARAMS)
    assert result["name"] == name
    assert result["ok"] is expected
    assert result["detail"]


@pytest.mark.parametrize("name", sorted(checks.REGISTRY))
def test_access_denied_is_pending(name):
    def denied(service, **kwargs):
        raise ClientError({"Error": {"Code": "AccessDeniedException"}}, service)

    [result] = checks.run_checks(denied, [{"name": name, "level": "advice"}], PARAMS)
    assert result["ok"] is None
    assert result["level"] == "advice"
    assert "role lacks permission" in result["detail"]


def test_unknown_check_does_not_call_any_service():
    def forbidden(service, **kwargs):
        pytest.fail(f"Unexpected client request for {service}")

    [result] = checks.run_checks(forbidden, [{"name": "unregistered_check"}], {})
    assert result["ok"] is None
    assert result["detail"] == "Unknown check."


def test_rds_port_requires_only_the_planned_security_group():
    database_group = dict(DB_GROUP, IpPermissions=[
        dict(DB_RULE, UserIdGroupPairs=[{"GroupId": "sg-web"}, {"GroupId": "sg-other"}]),
    ])
    clients = {"rds": RDS(DATABASE), "ec2": EC2(groups=[WEB_GROUP, database_group])}
    assert checks.rds_port_only_from_sg(clients.__getitem__, PARAMS).ok is False


@pytest.mark.parametrize(("required", "advice", "expected"), [
    ([True], [True], "pass"),
    ([True], [None], "pass"),
    ([True], [False], "warn"),
    ([None], [False], "pending"),
    ([None, False], [True], "fail"),
])
def test_summarize(required, advice, expected):
    results = [{"ok": value, "level": "required"} for value in required]
    results += [{"ok": value, "level": "advice"} for value in advice]
    assert checks.summarize(results) == expected


def test_cloudtrail_returns_only_bounded_event_metadata():
    since = datetime(2020, 1, 1, tzinfo=timezone.utc)
    recent = datetime(2020, 1, 3, tzinfo=timezone.utc)
    older = datetime(2020, 1, 2, tzinfo=timezone.utc)
    trail = CloudTrail({
        "CreateVpc": [{"EventName": "CreateVpc", "EventTime": older, "CloudTrailEvent": "raw"}],
        "CreateSubnet": [{
            "EventName": "CreateSubnet", "EventTime": recent, "CloudTrailEvent": "raw",
            "Resources": [{"ResourceName": "x" * 100} for _ in range(4)],
        }],
    })

    def client(service):
        assert service == "cloudtrail"
        return trail

    assert checks.cloudtrail_seen(client, ["CreateVpc", "CreateSubnet"], since) == [
        {"event": "CreateSubnet", "time": recent.isoformat(), "resources": ["x" * 80] * 3},
        {"event": "CreateVpc", "time": older.isoformat(), "resources": []},
    ]
    assert trail.requested == ["CreateVpc", "CreateSubnet"]
