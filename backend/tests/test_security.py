import ast
import re
from pathlib import Path

import pytest
import yaml


BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
READ_ONLY_ACTIONS = {
    "ec2:DescribeVpcs", "ec2:DescribeSubnets", "ec2:DescribeNatGateways",
    "ec2:DescribeSecurityGroups", "ec2:DescribeInstances", "rds:DescribeDBInstances",
    "cloudwatch:DescribeAlarms", "s3:ListAllMyBuckets", "s3:GetBucketPublicAccessBlock",
    "budgets:ViewBudget",  # AWS authorizes DescribeBudgets with this read action.
    "cloudtrail:LookupEvents",
}
DATA_DENIES = {
    "secretsmanager:GetSecretValue", "ssm:GetParameter*", "s3:GetObject*", "kms:Decrypt",
    "rds-data:*", "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
    "dynamodb:PartiQLSelect", "logs:GetLogEvents", "logs:FilterLogEvents", "logs:StartQuery",
    "logs:GetQueryResults", "ec2:GetPasswordData", "ec2:GetConsoleOutput", "ec2:GetConsoleScreenshot",
    "rds:DownloadDBLogFilePortion", "lambda:GetFunction", "athena:GetQueryResults", "sts:AssumeRole",
}
LAMBDA_LOG_POLICY = "arn:${AWS::Partition}:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"


class CloudFormationLoader(yaml.SafeLoader):
    pass


CloudFormationLoader.add_constructor("!Ref", lambda loader, node: {"Ref": loader.construct_scalar(node)})
CloudFormationLoader.add_constructor("!Sub", lambda loader, node: {"Fn::Sub": loader.construct_scalar(node)})
CloudFormationLoader.add_constructor("!GetAtt", lambda loader, node: {
    "Fn::GetAtt": loader.construct_scalar(node).split(".", 1),
})


def items(value):
    return value if isinstance(value, list) else [value]


def statements(properties):
    document = properties.get("PolicyDocument", {})
    return items(document.get("Statement", []))


def test_bundled_connection_template_matches_onboarding_template():
    source = ROOT / "onboarding" / "connect-readonly-role.yaml"
    bundled = ROOT / "extension" / "sidepanel" / "connect-readonly-role.yaml"
    assert bundled.read_bytes().replace(b"\r\n", b"\n") == source.read_bytes().replace(b"\r\n", b"\n")


def test_onboarding_role_is_read_only_with_explicit_denies():
    template = yaml.load((ROOT / "onboarding" / "connect-readonly-role.yaml").read_text(encoding="utf-8"),
                         Loader=CloudFormationLoader)
    roles = [r["Properties"] for r in template["Resources"].values() if r["Type"] == "AWS::IAM::Role"]
    [role] = roles
    assert not role.get("ManagedPolicyArns")
    assert not any(r["Type"] in {"AWS::IAM::Policy", "AWS::IAM::ManagedPolicy"}
                   for r in template["Resources"].values())
    allows = set()
    explicit_denies = set()
    for policy in role["Policies"]:
        for statement in statements(policy):
            if statement["Effect"] == "Allow":
                assert "NotAction" not in statement
                allows.update(items(statement["Action"]))
            elif statement["Effect"] == "Deny" and statement["Resource"] == "*" and "Condition" not in statement:
                explicit_denies.update(items(statement.get("Action", [])))
    assert allows
    assert allows <= READ_ONLY_ACTIONS, f"Unexpected onboarding role actions: {allows - READ_ONLY_ACTIONS}"
    assert DATA_DENIES <= explicit_denies, f"Missing explicit denies: {DATA_DENIES - explicit_denies}"
    [trust] = items(role["AssumeRolePolicyDocument"]["Statement"])
    assert trust["Action"] == "sts:AssumeRole"
    assert trust["Principal"] == {"AWS": {"Fn::Sub": "arn:aws:iam::${TrustedAccountId}:root"}}
    assert trust["Condition"]["StringEquals"]["sts:ExternalId"] == {"Ref": "ExternalId"}
    assert trust["Condition"]["ArnEquals"]["aws:PrincipalArn"] == {
        "Fn::Sub": "arn:aws:iam::${TrustedAccountId}:role/ProfessionalBeginnerConnector",
    }


@pytest.fixture(scope="module")
def synthesized(tmp_path_factory):
    from aws_cdk import App
    from aws_cdk.assertions import Template
    from stacks.pb_stack import ProfessionalBeginnerStack

    with pytest.MonkeyPatch.context() as env:
        env.chdir(BACKEND)
        app = App(outdir=str(tmp_path_factory.mktemp("cdk-synth")))
        stack = ProfessionalBeginnerStack(
            app, "SecurityTest", extension_id="a" * 32, auth_domain_prefix="pb-security-test",
            analyzer_model_id="test-analyzer", writer_model_id="test-writer",
            alert_email="alerts@example.invalid", monthly_budget_usd=20,
        )
        return Template.from_stack(stack).to_json()


def is_lambda_log_policy(value):
    return value in (
        LAMBDA_LOG_POLICY.replace("${AWS::Partition}", "aws"),
        {"Fn::Sub": LAMBDA_LOG_POLICY},
        {"Fn::Join": ["", ["arn:", {"Ref": "AWS::Partition"},
                          ":iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"]]},
    )


def test_synthesized_lambdas_have_no_wildcard_actions(synthesized):
    resources = synthesized["Resources"]
    functions = {name: r["Properties"] for name, r in resources.items() if r["Type"] == "AWS::Lambda::Function"}
    assert functions
    violations = []
    for name, properties in functions.items():
        role_arn = properties["Role"]
        role_id, attr = role_arn["Fn::GetAtt"]
        assert attr == "Arn" and resources[role_id]["Type"] == "AWS::IAM::Role"
        role = resources[role_id]["Properties"]
        policies = [(role_id, role, True)]
        for policy in role.get("Policies", []):
            policies.append((policy["PolicyName"], policy, True))
        for policy_arn in role.get("ManagedPolicyArns", []):
            if isinstance(policy_arn, dict) and "Ref" in policy_arn:
                managed = policy_arn["Ref"]
                assert resources[managed]["Type"] == "AWS::IAM::ManagedPolicy"
                policies.append((managed, resources[managed]["Properties"], True))
            elif not is_lambda_log_policy(policy_arn):
                violations.append(f"{name}: managed policy {policy_arn} could not be checked offline")
        for policy_id, resource in resources.items():
            policy = resource.get("Properties", {})
            attached = {"Ref": role_id} in policy.get("Roles", [])
            if "PolicyDocument" in policy:
                policies.append((policy_id, policy, attached))
        for policy_id, policy, attached in policies:
            for statement in statements(policy):
                principal = statement.get("Principal", {})
                applies = attached or (
                    isinstance(principal, dict) and role_arn in items(principal.get("AWS", []))
                )
                if not applies or statement["Effect"] != "Allow":
                    continue
                if "NotAction" in statement:
                    violations.append(f"{name}: {policy_id} grants permissions through NotAction")
                for action in items(statement.get("Action", [])):
                    if not isinstance(action, str) or "*" in action or "?" in action:
                        violations.append(f"{name}: {policy_id} grants {action}")
    assert not violations, "\n".join(violations)


def test_events_bucket_blocks_public_access_and_requires_ssl(synthesized):
    resources = synthesized["Resources"]
    bucket = synthesized["Outputs"]["EventsBucket"]["Value"]
    bucket_id = bucket["Ref"]
    assert resources[bucket_id]["Type"] == "AWS::S3::Bucket"
    properties = resources[bucket_id]["Properties"]
    encryption = properties["BucketEncryption"]["ServerSideEncryptionConfiguration"]
    assert any(rule["ServerSideEncryptionByDefault"].get("SSEAlgorithm") == "aws:kms"
               and rule["ServerSideEncryptionByDefault"].get("KMSMasterKeyID") for rule in encryption)
    flags = properties["PublicAccessBlockConfiguration"]
    assert all(flags.get(flag) is True for flag in (
        "BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets",
    ))
    bucket_arn = {"Fn::GetAtt": [bucket_id, "Arn"]}
    objects_arn = {"Fn::Join": ["", [bucket_arn, "/*"]]}
    for resource in resources.values():
        policy = resource.get("Properties", {})
        if resource["Type"] == "AWS::S3::BucketPolicy" and policy.get("Bucket") == bucket:
            for statement in statements(policy):
                condition = statement.get("Condition", {}).get("Bool", {})
                if (statement["Effect"] == "Deny"
                        and statement.get("Principal") in ("*", {"AWS": "*"})
                        and {"s3:*", "*"} & set(items(statement.get("Action", [])))
                        and condition.get("aws:SecureTransport") in ("false", False)
                        and bucket_arn in items(statement["Resource"])
                        and objects_arn in items(statement["Resource"])):
                    return
    pytest.fail("The events bucket must deny insecure transport for the bucket and all objects.")


def loaded_names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def test_handlers_do_not_print_request_data():
    handlers = BACKEND / "lambdas" / "handlers.py"
    tree = ast.parse(handlers.read_text(encoding="utf-8"), filename=str(handlers))
    unsafe_lines = []
    for function in tree.body:
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        arguments = function.args.posonlyargs + function.args.args
        tainted = {arg.arg for arg in arguments if re.fullmatch(r"event|request", arg.arg)}
        if not tainted:
            continue
        nodes = list(ast.walk(function))
        previous = set()
        while tainted != previous:
            previous = tainted.copy()
            for node in nodes:
                if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                    if node.value is not None and loaded_names(node.value) & tainted:
                        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                        tainted.update(n.id for target in targets for n in ast.walk(target)
                                       if isinstance(n, ast.Name))
        for node in nodes:
            if isinstance(node, ast.Call) and (
                isinstance(node.func, ast.Name) and node.func.id == "print"
                or isinstance(node.func, ast.Attribute) and node.func.attr == "print"
            ) and loaded_names(node) & tainted:
                unsafe_lines.append(node.lineno)
    assert not unsafe_lines, f"handlers.py prints request data at lines {unsafe_lines}"
