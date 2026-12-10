# ProfessionalBeginner

ProfessionalBeginner is a Chrome extension that guides you through AWS setup and verifies resource settings using a read-only role. This guide sets up the extension and its AWS backend.

## 1. Create an AWS account

Choose **Sign up for AWS (new)** and select the **Free plan** if eligible. Use **US East (Ohio), `us-east-2`** for your AWS project. After signing in, open **Profile → Manage profile → Security** and turn on multi-factor authentication (MFA). Use this MFA-protected profile for the rest of the setup. [New AWS sign-up](https://docs.aws.amazon.com/accounts/latest/reference/sign-in-new.html) · [AWS Settings and MFA](https://docs.aws.amazon.com/accounts/latest/reference/use-aws-settings.html)

## 2. Set up Amazon Bedrock

In the AWS Console in **US East (Ohio)**, open **Amazon Bedrock → Model catalog**. This guide defaults to **Amazon Ergo 1.0** for planning and explanations. The foundation model ID is `amazon.ergo-1.0` and the US Geo inference profile ID to put in `backend/cdk.json` is `us.amazon.ergo-1.0`. [Amazon Ergo 1.0 model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html)

New Free plan accounts may see **“not available for this account”** on an Anthropic model. Use the Ergo default in that case. If you choose an Anthropic model that requires the one-time use-case form, submit it through the model catalog. To switch models, change the relevant `analyzer_model_id` or `writer_model_id` in `backend/cdk.json` to an available Converse model or inference profile and redeploy the backend. Keep Bedrock model invocation logging disabled. [Bedrock model access](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html) · [Invocation logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html)

## 3. Install the developer tools

Install Node.js 22 or newer, Python 3.12, and AWS CLI **2.32.0 or newer**. In PowerShell at the repository root, install the CDK CLI and create a Python virtual environment.

```powershell
npm install -g aws-cdk
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/tests/requirements.txt
cdk --version
```

Install Gitleaks with `winget install --exact --id Gitleaks.Gitleaks` on Windows or `brew install gitleaks` on macOS. Enable the repository's pre-commit secret scan with `git config core.hooksPath .githooks`. [Gitleaks installation](https://github.com/gitleaks/gitleaks#installing)

Use the named profile `pb`. Choose your AWS project and complete MFA when the browser opens. The CLI keeps the temporary session on your developer machine. The extension uses Cognito and the separate read-only role. [AWS CLI installation](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) · [Browser-based CLI sign-in](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html) · [CDK setup](https://docs.aws.amazon.com/cdk/v2/guide/getting-started.html)

```powershell
aws login --profile pb
aws configure set region us-east-2 --profile pb
```

## 4. Load the unpacked extension

Open `chrome://extensions`, turn on **Developer mode**, and choose **Load unpacked**. Select the repository's `extension` folder and copy the ID shown on the ProfessionalBeginner card. [Chrome extension setup](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world)

In [backend/cdk.json](backend/cdk.json), fill in these context values before deploying.

| Context setting | Value |
| --- | --- |
| `extension_id` | The ID from Chrome. CDK uses it for the sign-in redirect and the API's allowed origin. |
| `region` | `us-east-2`, the region you configured for the AWS CLI and Bedrock. |
| `auth_domain_prefix` | An available lowercase Cognito domain prefix. |
| `analyzer_model_id` | `us.amazon.ergo-1.0` for planning. |
| `writer_model_id` | `us.amazon.ergo-1.0` for explanations. |
| `alert_email` | The address that receives AWS budget alerts. |
| `monthly_budget_usd` | Your alert budget in USD. The default is 20. |

## 5. Bootstrap and deploy CDK

Bootstrap once per AWS account and region. Review the CDK changes and confirm the target account, region and IAM changes before deploying. These commands start in the repository root and write `outputs.json` there.

```powershell
cd backend
cdk bootstrap --profile pb --app '..\.venv\Scripts\python.exe app.py'
cdk diff --profile pb --app '..\.venv\Scripts\python.exe app.py'
cdk deploy --profile pb --app '..\.venv\Scripts\python.exe app.py' --outputs-file ../outputs.json
cd ..
```

On macOS or Linux, use `--app '../.venv/bin/python app.py'` from `backend`. Keep your local deployment settings out of Git. [CDK bootstrap](https://docs.aws.amazon.com/cdk/v2/guide/ref-cli-cmd-bootstrap.html) · [CDK deploy](https://docs.aws.amazon.com/cdk/v2/guide/ref-cli-cmd-deploy.html)

## 6. Configure and reload the extension

From the repository root, run the configuration script. It writes the deployed API and Cognito settings into `extension/config.js` and adds their exact hosts to the manifest. Use `--check` to preview those changes. Return to `chrome://extensions` and click **Reload** on the ProfessionalBeginner card. Repeat this step after a deployment that changes the outputs.

```powershell
python scripts/configure_extension.py outputs.json
```

## 7. Sign in and connect an AWS account

1. Use an invited account to sign in to the extension, then choose **Connect account** to see your trusted service account ID and unique external ID. See [Invite-only testers](#invite-only-testers) to create your first account.
2. In the AWS Console for the account you want to guide, open **CloudFormation → Create stack**. Upload [onboarding/connect-readonly-role.yaml](onboarding/connect-readonly-role.yaml). Name the stack, for example `professional-beginner-readonly`.
3. Fill `TrustedAccountId` and `ExternalId` using the values shown by the extension. Review the role and its explicit denies, acknowledge that the template creates a named IAM role, and create the stack.
4. After the stack reaches **CREATE_COMPLETE**, copy **RoleArn** from **Outputs**. Paste the role ARN into the extension and choose **Connect**. [CloudFormation console instructions](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/cfn-console-create-stack.html)

## Invite-only testers

Self-service sign-up is turned off because AI requests are billed to the deployment owner. Use the owner's `pb` CLI profile to create Cognito users for approved testers. Include yourself if this is your first sign-in.

### Invite a tester

From the repository root, read `UserPoolId` and `Region` from the `ProfessionalBeginner` entry in `outputs.json`. If the output omits the pool ID, use the ID shown under **Amazon Cognito → User pools** for this deployment. Replace the sample email with an address you have verified belongs to the tester. Cognito generates the temporary password and sends the invitation directly. The tester opens the extension, signs in with their email, and sets their own password at first sign-in. [Cognito administrator-created users](https://docs.aws.amazon.com/cognito/latest/developerguide/how-to-create-user-accounts.html)

```powershell
$stackOutputs = (Get-Content -Raw ./outputs.json | ConvertFrom-Json).ProfessionalBeginner
$poolId = $stackOutputs.UserPoolId
if (-not $poolId) { $poolId = Read-Host 'User pool ID from the Cognito console' }
$region = $stackOutputs.Region
$testerEmail = 'tester@example.com'
$testerUsername = aws cognito-idp admin-create-user --user-pool-id $poolId --username $testerEmail `
  --user-attributes "Name=email,Value=$testerEmail" "Name=email_verified,Value=true" `
  --desired-delivery-mediums EMAIL `
  --profile pb --region $region --query 'User.Username' --output text
```

### Remove a tester

Set `$testerUsername` to the Cognito username returned when the invite was created. Use the same `$poolId` and `$region`. Disable the user to block new sign-ins, then delete the Cognito user if the removal is permanent. An already issued API access token can remain usable until it expires, up to one hour. [Disable a Cognito user](https://docs.aws.amazon.com/cli/latest/reference/cognito-idp/admin-disable-user.html) · [Delete a Cognito user](https://docs.aws.amazon.com/cli/latest/reference/cognito-idp/admin-delete-user.html) · [Token revocation](https://docs.aws.amazon.com/cognito/latest/developerguide/token-revocation.html)

```powershell
aws cognito-idp admin-disable-user --user-pool-id $poolId --username $testerUsername --profile pb --region $region
aws cognito-idp admin-delete-user --user-pool-id $poolId --username $testerUsername --profile pb --region $region
```

## 8. Tear everything down

1. Delete the read-only role stack in the connected account's CloudFormation console. This revokes the extension's ability to assume the role.
2. In the backend account, confirm the account and region before running the commands below. Destroying the backend deletes the project's saved plans and profile data.

   ```powershell
   cd backend
   cdk destroy --profile pb --app '..\.venv\Scripts\python.exe app.py'
   cd ..
   ```

3. CDK retains the usage events bucket. Find its name under `EventsBucket` in `outputs.json`. After confirming the name and account, use **Empty** and then **Delete** in the S3 console to permanently remove the bucket and its stored events. [Deleting an S3 bucket](https://docs.aws.amazon.com/AmazonS3/latest/userguide/delete-bucket.html)
4. After deleting the events bucket, open **KMS → Customer managed keys** in the same region. Find the retained key with the description **ProfessionalBeginner anonymous usage events**. Confirm the key belongs to this deployment and is unused elsewhere, then choose **Schedule key deletion**. [AWS KMS key deletion](https://docs.aws.amazon.com/kms/latest/developerguide/deleting-keys.html)
5. Review any remaining bootstrap resources or retained resources in CloudFormation. Remove the `CDKToolkit` stack and its retained assets only if no other CDK apps use them. Review services created separately during a guide for continued charges.
6. Remove ProfessionalBeginner from `chrome://extensions` and sign out of your developer AWS CLI profile with `aws logout --profile pb`.

## What it costs

Bedrock model calls and guardrail checks are billed by usage. The backend may also incur charges for API Gateway, Lambda, Cognito, DynamoDB, CloudWatch, Firehose, S3, and KMS. Services you create while following a guide are billed separately and some, such as EC2 and RDS, can keep accruing costs while idle. Check the selected region and account plan before deploying. The CDK budget sends email when it crosses alert thresholds. Spending can continue after an alert. [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) · [AWS Pricing Calculator](https://calculator.aws/) · [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)

## Privacy

1. No field anywhere for AWS keys. Account access = read-only role in the user's account.
2. Secret-looking text (AWS keys, tokens, API keys, private keys, passwords, connection strings) is removed ON DEVICE before sending (`extension/lib/redact.js`) and again server-side (`backend/lambdas/pb/redact.py`). Tell the user when it happens.
3. Overlay never reads input values; skips password fields entirely.
4. Passwords go to AWS Secrets Manager in the user's account; the role explicitly DENIES reading secret values, objects, logs, table items.
5. Backend never logs request bodies, tokens or headers.
6. Always tell the user, in one short line, whenever something happens in the background.
