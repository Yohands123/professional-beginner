#!/usr/bin/env python3
import aws_cdk as cdk

from stacks.pb_stack import ProfessionalBeginnerStack

app = cdk.App()


def ctx(name, default=None, required=False):
    v = app.node.try_get_context(name)
    if v in (None, "") and required:
        raise SystemExit(f"Missing context '{name}'. Set it in cdk.json or pass -c {name}=...")
    return v if v not in (None, "") else default


ProfessionalBeginnerStack(
    app, "ProfessionalBeginner",
    extension_id=ctx("extension_id", required=True),
    auth_domain_prefix=ctx("auth_domain_prefix", required=True),
    analyzer_model_id=ctx("analyzer_model_id", required=True),
    writer_model_id=ctx("writer_model_id", required=True),
    alert_email=ctx("alert_email", required=True),
    monthly_budget_usd=int(ctx("monthly_budget_usd", 20)),
    env=cdk.Environment(region=ctx("region", "ca-central-1")),
)
app.synth()
