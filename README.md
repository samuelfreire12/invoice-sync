# Invoice Sync

A webhook integration that receives invoices, checks them and saves them in HubSpot, **without losing or duplicating any**. It runs on AWS Lambda, SQS and DynamoDB, and Terraform creates everything.

**[Live demo](https://ildtcazvoblxiadt33gamehte40huxgl.lambda-url.us-east-2.on.aws/)**: send an invoice, repeat it, break it or take the CRM down, and watch what happens.

```mermaid
flowchart LR
    B[Billing system] -- signed webhook --> A[Lambda: receive]
    A -- save once --> D[(DynamoDB)]
    A --> Q[[SQS queue]]
    Q --> W[Lambda: process]
    W -- claim and record --> D
    W -- create or update --> H[HubSpot]
    Q -- after 6 attempts --> E[[Error queue]]
    E --> M[Email alert]
```

## What can go wrong, and what happens

| Problem | Answer |
|---|---|
| The same event arrives twice | It is saved with a conditional write and processed once |
| Two workers take the same event | One claims it; the other waits |
| A worker stops halfway | Its claim expires and the event is processed again |
| The totals don't add up | The invoice is rejected with the reason, and nothing reaches HubSpot |
| HubSpot is down or limits requests | It is retried after 30, 60, 120, 240 and 480 seconds, or when HubSpot asks |
| HubSpot stays down | The invoice moves to the error queue and an email goes out |
| HubSpot saved it, but the answer was lost | Repeating is safe: deals are matched by invoice number and contacts by email |
| Someone sends a fake webhook | It is refused: each request needs an HMAC signature less than 5 minutes old |

SQS delivers each message *at least* once, so exactly-once delivery is not assumed anywhere. Every step can be repeated safely instead.

## Try it without an AWS account

AWS and the CRM are simulated on your computer.

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

pytest
python -m scripts.run_local          # open http://127.0.0.1:8000
```

## Technical decisions

- **DynamoDB instead of a relational database:** the only access is by event ID, and conditional writes solve duplicates in a single step.
- **Two functions:** the sender gets an answer in milliseconds, even when HubSpot is slow.
- **Extraction is replaceable:** `extract.py` reads the text with rules today. An LLM can take its place, because validation checks the result either way.
- **A refused HubSpot key is retried:** someone can fix the key without losing invoices.
- **No secrets in the code or the Terraform state:** they are stored encrypted in Parameter Store, and each function can read only its own.
- **Limits:** at most two workers at a time, 300 demo runs a day, and a budget alert. The demo reuses 40 invoice numbers, so it cannot fill the CRM.

## Deploy

You need Terraform 1.9 or later, a personal AWS account and an AWS CLI profile named `invoice-sync`. Terraform and the scripts stop if the credentials belong to any other account.

```bash
aws login --profile invoice-sync                             # needs AWS CLI 2.32 or later
cp infra/terraform.tfvars.example infra/terraform.tfvars     # then fill it in
terraform -chdir=infra init
terraform -chdir=infra apply

python -m scripts.set_secret webhook
python -m scripts.send_webhook evt-1001
```

Until a HubSpot key is set, invoices go to a simulated CRM. To connect HubSpot, create a service key with these scopes: `crm.objects.contacts.read`, `crm.objects.contacts.write`, `crm.objects.deals.read`, `crm.objects.deals.write` and `crm.schemas.deals.write`. Then run:

```bash
python -m scripts.set_secret hubspot
python -m scripts.hubspot_setup
```

### Repair failed invoices

Fix the cause first. Then send them back to the main queue:

```bash
aws sqs start-message-move-task --profile invoice-sync --region "$(terraform -chdir=infra output -raw region)" \
  --source-arn "$(terraform -chdir=infra output -raw error_queue_arn)" \
  --destination-arn "$(terraform -chdir=infra output -raw queue_arn)"
```

### Remove everything

```bash
aws ssm delete-parameters --profile invoice-sync --region "$(terraform -chdir=infra output -raw region)" \
  --names /invoice-sync/webhook-secret /invoice-sync/hubspot-token
terraform -chdir=infra destroy
```
