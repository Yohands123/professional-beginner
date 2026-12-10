# ProfessionalBeginner interview demo

**Length** Three minutes.

## Before the interview

- Sign in to the extension with an invited tester account and connect a sandbox AWS account. Open the AWS Console in the region you'll use on screen.
- Rehearse with a public sample repo whose plan includes VPC and a security group. Pick a repo that reliably triggers a useful question. Use fresh resource names for the live run so an earlier resource can't be mistaken for a new one.
- Keep a short recording of a successful rehearsal open. Capture the question, the plan, the security group preview, and the verified checkmark and beaker fill. Crop out account identifiers and unrelated tabs.

## Three-minute script

| Time | Show | Say |
| --- | --- | --- |
| 0:00–0:20 | Paste the public GitHub link and click **Make my plan**. | “ProfessionalBeginner takes a repo and gives me a starting plan for getting the app onto AWS.” |
| 0:20–0:45 | Answer one question that changes the plan. Point out the recommended answer and **Not sure, pick for me**. | “It asks one question at a time, and only when the answer could change the setup.” |
| 0:45–1:05 | Show a **Needed** VPC card and one **Recommended** card. Point to the reason and estimated monthly cost on each. Click **Start guided setup**. | “I can see why each service is here and what it may cost before I create anything.” |
| 1:05–1:45 | Follow the VPC spotlight through **VPC and more**, the name, and **NAT gateways → None** for this rehearsal plan. Click **Create VPC** yourself, then click **Done** to verify it. | “The spotlight gives me one thing to do in the console. This setup skips a NAT gateway because the demo app doesn't need one.” |
| 1:45–2:25 | Open the guided security group step. At the highlighted name field, click **Fill it for me**. Read the values in the preview and click **Fill**. Select the demo VPC, follow the planned rules, and click **Create security group** yourself. | “Here I ask it to fill the name and description. I review the preview and still decide when to create the group.” |
| 2:25–2:40 | Click **Done**. Show the passing settings check, the ✓ beside the step, and the next beaker layer filling from the bottom. Point out **We saw: CreateSecurityGroup** if it has arrived. | “The checkmark comes from what AWS reports. Each verified service fills another layer of the beaker.” |
| 2:40–3:00 | Leave the verified guide on screen. | “Verification uses a read-only AWS role with a per-user external ID to check CloudTrail events and resource settings. Autofill previews approved values, keeps credentials out of its scope, and leaves the final Create click to the user.” |

## What to do if something breaks mid-demo

- **Analysis stalls or the questionnaire differs from rehearsal.** Show the rehearsal's question and plan, label them as recorded, then move to the live guide if it's ready.
- **The spotlight can't find a control.** Use **Open the right page** and show the guide's fallback hint. Confirm the region and use the visible label to find the correct control. If autofill is unavailable, enter the planned name manually.
- **AWS denies an action or verification is pending.** Leave the actual result visible. Explain that CloudTrail can lag and that **Done** checks resource settings directly. Show the verified recording for the checkmark and beaker if the live state hasn't caught up.
- **You run out of time.** Jump to the recorded verification and give the two security sentences. After the interview, remove the sandbox resources created for the demo.
