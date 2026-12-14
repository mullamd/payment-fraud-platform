# Architecture

Real-time payment fraud detection platform on AWS. Card payments stream through Kafka and are scored by a serverless rules engine; an AI agent investigates the suspicious ones, and an analyst reads its findings in the risk analytics portal.

> All data is synthetic. No real customer, card, or account data is used anywhere in this project.

**Built or planned?** This document describes the whole design. What is **built**: the simulator, Kafka, rules scoring, DynamoDB, S3 with Athena, the investigation agent, the portal on EKS, and the three pipelines. Everything else is marked **(planned)**.

## 1. High-level flow

```mermaid
flowchart LR
    SIM[Transaction simulator] --> RAW[(MSK topic<br/>payments.raw)]
    RAW --> SCORE[Scoring Lambda<br/>5 rules]
    SCORE --> DDB[(DynamoDB<br/>decisions + profiles)]
    SCORE --> S3[(S3 data lake<br/>Glue + Athena)]
    JOB[Pipeline job<br/>a person starts it] --> AGENT[Fraud Investigation Agent<br/>Lambda]
    AGENT <--> CLAUDE[Claude on<br/>Amazon Bedrock]
    AGENT -- reads the case,<br/>saves the report --> DDB
    PORTAL[risk-analytics-portal<br/>Streamlit on EKS] -- read only --> DDB
    PORTAL --> PERSON[Analyst decides]
```

Planned, not in the picture: the XGBoost model, the topics `payments.decisions` and `payments.dlq`, starting the agent from the table's stream, and analyst emails.

## 2. Components

| Component | Technology | Responsibility |
|---|---|---|
| Transaction simulator | Python producer | Generates synthetic card payments (normal traffic + injected fraud patterns) |
| Event streaming | Amazon MSK (Kafka), IAM auth, TLS | Durable, ordered stream of payments; topic `payments.raw` (`payments.decisions` and `payments.dlq` planned) |
| Fraud scoring | AWS Lambda (container image), MSK event source mapping | Applies the five rules; returns `APPROVE` / `REVIEW` / `BLOCK` (XGBoost model planned) |
| Decision store | Amazon DynamoDB (on-demand, Streams enabled) | Live decisions, customer behaviour profiles, and the agent's reports |
| Analytics store | Amazon S3 + AWS Glue Data Catalog + Amazon Athena | Partitioned decision history for SQL analytics |
| Fraud Investigation Agent | AWS Lambda + Amazon Bedrock (Claude, tool use) | Investigates `REVIEW` / `BLOCK` cases with read-only tools and writes an evidence-based report |
| Analyst portal | `risk-analytics-portal` repository: Streamlit on Amazon EKS | Totals, riskiest payments, agent reports, charts, one card's history; read only (analyst decisions and "Ask AI" planned) |
| Image registry | Amazon ECR | Stores container images; basic vulnerability scan on push (Amazon Inspector planned) |
| Infrastructure | AWS CloudFormation: shared foundation in `cloudformation-infra`, app infrastructure in each app repository's `infra/` | All AWS resources and permissions as code, owned by the team that uses them |
| CI/CD | GitLab CI/CD with OIDC, one pipeline per repository | Each repository tests, builds and deploys only what it owns |

## 3. Kafka design

| Topic | Key | Purpose |
|---|---|---|
| `payments.raw` | `card_id` | Incoming payments. Keying by card keeps each card's events in order, which velocity rules depend on |
| `payments.decisions` (planned) | `card_id` | Scoring results for downstream consumers |
| `payments.dlq` (planned) | `card_id` | Records that failed processing after retries |

- **MSK Serverless** (stack `fraud-streaming`), created only while testing: no brokers to size; about $0.75 per hour.
- IAM access control on port 9098 and TLS in transit; encryption at rest with an AWS-owned key (MSK Serverless has no customer-key setting; the fraud key protects what we keep, in DynamoDB and S3).

## 4. Fraud scoring

**Rules engine** (each rule records why it fired, for auditability):

| Rule | Signal |
|---|---|
| Velocity | Many transactions for one card in a short window |
| Amount spike | Amount far above the customer's rolling average |
| Geo mismatch | Country differs from recent activity in an implausible time |
| New device | Payment from a device not seen for this card |
| High-risk merchant | Merchant category with elevated fraud rates |

Code: `src/pfp/rules.py` (rules, weights, thresholds), `src/pfp/profiles.py`, `services/scoring/handler.py` (Lambda entry point). Each rule adds a weight; the weights add up to the risk score (capped at 1.0). Only **approved** payments update a card's profile: a REVIEW or BLOCK must not teach the profile the fraudster's device, country or amounts.

**MVP: rules only.** Decisions carry `model_version: "none"` and `model_score: null`. On 5,000 simulated payments the rules flag every injected fraud pattern with no false alarms; that only shows the rules match the simulator's patterns, not real-world accuracy, which is why the model comes next.

**ML model (planned):** XGBoost trained on simulator data, packaged into the Lambda container image.

**Decision:** the risk score (rules only today; rules and model score combined later) is mapped to `APPROVE` (< 0.40), `REVIEW` (0.40–0.80) or `BLOCK` (≥ 0.80). Every decision stores the rules fired, the model score, and the model version.

**Customer profiles** (rolling average amount, last country, recent devices, recent timestamps) live in DynamoDB and are updated per transaction.

This is **near-real-time monitoring**: payments are scored just after they are published to Kafka. Inline authorization scoring (a synchronous API that the payment waits for) can reuse the same rules and model and is a possible future extension.

## 5. Fraud Investigation Agent

An AI agent investigates `REVIEW` and `BLOCK` payments the way an analyst would: it looks up facts with tools, weighs them, and writes a structured report. **The agent recommends; a human decides.**

```mermaid
flowchart LR
  JOB["Pipeline job<br/>investigate:dev"] --> L["Agent Lambda"]
  L -->|"1. here is the case"| C["Claude<br/>Amazon Bedrock"]
  C -->|"2. look this up"| L
  L -->|"3. reads this case only"| D[("DynamoDB")]
  C -->|"4. report"| CHK{"Checked<br/>in code"}
  CHK -->|"5. saved on the payment"| D
  D --> P["Portal<br/>a person decides"]
```

### Investigation loop

1. A person starts the pipeline job `investigate:dev`. The Lambda takes the riskiest payments that still wait (`investigation_status` = `PENDING`), 3 by default and at most 10 per run, or one given `payment_id`.
2. Claude (Bedrock Converse API with tool use) decides which evidence it needs.
3. The Lambda runs the requested lookup and returns the result.
4. Steps 2 and 3 repeat, at most 8 lookups, until Claude hands in a report.
5. Code checks the report: the right shape, and every finding names a lookup that really answered. A bad report is sent back to be corrected.
6. The report is saved on the payment's own decision item, and the portal shows it.

### Tools (all read-only)

None of them takes an ID: Claude can't choose another card or payment, so text hidden in a payment can't make it read someone else's data.

| Tool | Answers |
|---|---|
| `get_case` | The flagged payment, its score and the rules that fired |
| `get_customer_profile` | The customer's normal behaviour **as it was when the payment was made** |
| `get_recent_activity` | The card's payments before this one |
| `get_later_activity` | The card's payments in the 24 hours after it |

All four read DynamoDB. Planned: longer history and cards that share a device (Athena), merchant profiles, similar past cases.

### Report

Structured JSON: `verdict` (`LIKELY_FRAUD` / `LIKELY_LEGIT` / `NEEDS_MORE_INFO`), `confidence`, `summary`, `evidence[]`, `recommended_actions[]`, `tools_used[]`. See [DATA-CONTRACT.md section 4](DATA-CONTRACT.md).

### Safety controls

| Control | Purpose |
|---|---|
| Narrow IAM role (`infra/products/fraud-agent`, inside the permissions boundary) | Reads two tables; may change only the two report fields on an item; may call one model. It cannot change a decision, block cards or contact anyone, even if the model were manipulated |
| Payment fields treated as untrusted data | Claude is told never to follow text found in fields such as merchant names, and the portal escapes everything it shows |
| Limits per payment: 8 lookups, 10 model calls, 60,000 tokens | A confused loop always ends; the case is then marked `FAILED` |
| Limits per run: 10 payments, one run at a time, started by a person | Cost control: about 1 cent per payment with Claude Haiku 4.5 |
| Lookups, token counts and verdict recorded | Audit trail on the item and in the Lambda log; the log never contains the report text |
| Finished reports are never replaced | A second run can't change what an analyst already read |

### Known limits

- The simulator's 78 flagged payments are all injected fraud, so the agent has not yet been measured on innocent payments that were flagged by mistake. That test comes before any real use.
- Reports can contain small slips, such as counting 6 payments where there were 7. That is why each finding shows its source and a person decides.

Planned: starting the agent from the table's stream, Bedrock Guardrails, analyst feedback (confirmed fraud or false positive), and emails.

## 6. Other GenAI features (planned, risk-analytics-portal)

| Feature | How it works | Guardrails |
|---|---|---|
| Ask AI (text-to-SQL) | Analyst asks a question in plain English; Bedrock writes Athena SQL; result shown as table/chart | `SELECT` only, allow-listed tables, forced `LIMIT`, read-only Athena workgroup with a bytes-scanned cap |
| Ask the agent | Follow-up questions on an investigation report | Same read-only tools and limits as the agent |
| Daily briefing | One-click summary of the day's fraud trends | Uses pre-aggregated metrics, not raw records |

## 7. Network and cost-aware design

- **No NAT gateway, no internet from private subnets.** Private resources reach AWS services only through VPC endpoints.
- MSK and the Scoring Lambda run in **private subnets** (the Lambda must be in the VPC to reach MSK). The Lambda reaches DynamoDB and S3 through **free gateway endpoints**. The MSK trigger (event source mapping) runs in the VPC and needs the `lambda` and `sts` **interface endpoints**.
- The **EKS worker node runs in a private subnet**. It pulls images only from ECR and joins the cluster through interface endpoints: `ecr.api`, `ecr.dkr`, `ec2`, `eks`, `eks-auth`, `sts`, `logs`, plus the S3 gateway endpoint for image layers. The endpoints `athena`, `glue` and `bedrock-runtime` are there for planned portal features.
- Interface endpoints cost about $0.01 per hour each per Availability Zone, so they are created only while MSK and EKS run (one AZ in dev, two in preprod and prod).
- The Investigation Agent runs **outside the VPC** and reaches Bedrock and DynamoDB directly, so it needs no endpoints and works while everything on demand is off. It is protected by its narrow IAM role.
- The portal is reached with `kubectl port-forward` for demos, avoiding a load balancer.

## 8. Security

- No long-lived credentials: GitLab authenticates to AWS with **OIDC**; the portal pod uses **EKS Pod Identity**.
- One least-privilege IAM role per component (scoring, agent, portal, each pipeline).
- Encryption at rest: the fraud KMS key for DynamoDB and S3, AWS-owned keys for MSK and CloudWatch Logs; TLS in transit.
- Images are scanned by ECR on push. Blocking a deployment on critical findings is planned (see [WORKFLOW.md](WORKFLOW.md)).
- Synthetic data only.

## 9. Three repositories and who owns what

Infrastructure, backend and user interface live in **separate repositories with separate pipelines**, the way platform, application and analytics teams split responsibility in a bank. Each application team **owns its own infrastructure**; the platform repository owns only guardrails and what everyone shares.

**Ownership rule:** a resource belongs to the team that uses it. It moves to the platform repository only when two or more teams need it. Guardrails (pipeline roles, the permissions boundary) always stay with the platform team.

| Repository | Owns | Uses from the platform repository |
|---|---|---|
| `cloudformation-infra` (platform team) | Bootstrap: GitLab OIDC provider, a deploy and execution role per repository, the permissions boundary. Shared CI templates (`ci/`, versioned tags, this repository pins `ci-v2`). Network: VPC, subnets, endpoints | — |
| `payment-fraud-platform` (this repository, fraud team) | `infra/`: KMS key, MSK, DynamoDB, S3, Glue, Athena, scoring, simulator and agent Lambdas, ECR repository, roles, security groups, dashboard. Backend code: simulator, scoring, investigation agent; tests; Dockerfile | Network, its pipeline roles, the boundary, CI templates |
| `risk-analytics-portal` (portal team) | `infra/`: EKS cluster and node group, ECR repository, portal pod role (read-only on fraud data). Streamlit portal, Dockerfile, Helm chart | Network, its pipeline roles, the boundary, CI templates |

The repositories share no application code. The backend and the portal agree on the shape of the data through [DATA-CONTRACT.md](DATA-CONTRACT.md). EKS belongs to the portal because it is the only workload on Kubernetes; MSK belongs to this repository because only the fraud services use Kafka. Either would move to the platform repository if a second team needed it.

### What this repository's `infra/` creates

Each stack is `pfp-<env>-<product>`, deployed with the shared CI templates (change set, safety check, approvals, destroy jobs).

| Product | Resources | Lifetime |
|---|---|---|
| `fraud-base` | **Deployed in dev (Step 14):** KMS key, ECR repository `fraud-scoring`, IAM role for the scoring Lambda (inside the permissions boundary), security groups for the Lambda and MSK (MSK accepts port 9098 only from the Lambda's group). **Added in Step 17c:** the simulator Lambda's role (Kafka write-only, on `payments.raw` only) and security group (outbound only to MSK on 9098); MSK also accepts 9098 from the simulator and from its own group (the Lambda Kafka trigger's pollers use the cluster's group); the scoring role may batch-write decisions and look up the brokers, and no longer writes to Kafka. | Always on (about $1 per month for the key) |
| `fraud-streaming` | Amazon **MSK Serverless** cluster `pfp-<env>-fraud-stream`: IAM sign-in only (port 9098), private subnets, reachable only through the MSK security group from `fraud-base`. Encrypted at rest with an AWS-owned key (MSK Serverless has no customer-key setting; the fraud key protects what we keep, in DynamoDB and S3) and always TLS in transit | On demand, about $0.75 per hour: the dev deploy is a manual ▶ button, the dev destroy is one click on ■ (the environment's stop action). MSK creates its own VPC endpoint in our subnets (tagged `AWSMSKManaged=true`) with the execution role's permissions; the platform allows exactly that, scoped by the tag. Proven in dev on 2026-12-10 (test cost about $0.25) |
| `fraud-data` | DynamoDB `pfp-<env>-fraud-decisions` (key `payment_id`, index `card-decided` on `card_id` + `decided_at`, a stream for starting the agent later) and `pfp-<env>-fraud-profiles` (key `card_id`): on-demand, fraud KMS key, point-in-time recovery, deletion protection in prod. S3 data lake `pfp-<env>-fraud-datalake-<account-id>` (fraud KMS key with a bucket key, public access blocked, TLS-only policy, `athena-results/` kept 7 days). Glue table `pfp_<env>_fraud.decisions` with partition projection on `dt` (no crawler). Athena workgroup `pfp-<env>-fraud-analytics` with a 1 GB per-query scan limit. The agent's reports are stored on the decision items; the Lambda functions are in `fraud-processing` and `fraud-agent` | Always on, about $0 when idle. Holds data: destroy needs typed confirmation and an empty bucket |
| `fraud-processing` | **Step 17c.** Scoring Lambda `pfp-<env>-fraud-scoring` (container image, private subnets, saves decisions to `fraud-data`) with its **Kafka trigger** on `payments.raw` (provisioned mode, 1 poller, batches of up to 100, starts at the oldest message, consumer group `pfp-<env>-fraud-scoring`). Simulator Lambda `pfp-<env>-fraud-simulator` (same image, command `simulator_handler.handler`). Log groups kept 7 days, decision counts from the logs (metric filters), dashboard `pfp-<env>-fraud-live`. The deploy job looks up the newest image and the session's Kafka brokers and passes them as parameters | On demand with `fraud-streaming`, about $0.20 per hour on top of Kafka. No data: one-click destroy (before `fraud-streaming`) |
| `fraud-agent` | **Step 19.** Investigation agent Lambda `pfp-<env>-fraud-agent` (the same image, command `agent_handler.handler`, outside the VPC), its role and a log group kept 7 days. The model ID is a parameter. Deployed and started with manual jobs | Always on, about $0 when idle; about 1 cent per payment investigated |
| `fraud-observability` (planned) | SNS topics, EventBridge rules including the security gate, CloudWatch alarms and dashboard | Always on (cents) |

The portal's read access is granted here: the fraud key policy and table permissions allow the portal pod role to decrypt and read.

### What this repository's pipeline does

```
validate ─► test ─► build ─► deploy ─► demo ─► destroy
                    one image  its own   send payments,  manual
                    to ECR     stacks    investigate
                    (scanned)  (ci-v2)   (manual)
```

The image gate, automatic verification and notifications are planned ([WORKFLOW.md](WORKFLOW.md), [NOTIFICATIONS.md](NOTIFICATIONS.md)). It signs in with its own OIDC role, may change only `pfp-*-fraud-*` stacks, and may create IAM roles only if they carry the permissions boundary. Stacks that create named IAM roles (like `fraud-base`) set `CAPABILITIES: CAPABILITY_NAMED_IAM` on their deploy jobs, supported by the shared templates from `ci-v2`. Infrastructure and code that belong together change in one merge request.

### The SSM contract

Every stack writes the names and IDs others need to **SSM Parameter Store**; pipelines and services read them. No repository hard-codes another's resource names or IDs.

| Parameter (example for dev) | Written by | Read by |
|---|---|---|
| `/pfp/dev/network/private-subnet-ids`, `/pfp/dev/network/endpoint-security-group-id` | `cloudformation-infra` (`network`) | `fraud-base`, `fraud-streaming`, `fraud-data`, portal EKS |
| `/pfp/dev/fraud-base/ecr/fraud-scoring` | `fraud-base` | backend build job, `fraud-processing`, `fraud-agent` |
| `/pfp/dev/fraud-base/sg/scoring`, `.../sg/msk`, `.../iam/scoring-role-arn` | `fraud-base` | `fraud-streaming`, `fraud-processing` |
| `/pfp/dev/fraud-base/sg/simulator`, `.../iam/simulator-role-arn` | `fraud-base` | `fraud-processing` (simulator Lambda) |
| `/pfp/dev/fraud-base/kms/key-arn` | `fraud-base` | `fraud-data`, `fraud-agent`, portal pod role grant |
| `/pfp/dev/fraud-streaming/msk/cluster-arn`, `.../msk/cluster-name` | `fraud-streaming` | scoring Lambda's Kafka trigger (ARN only); the simulator gets the broker addresses with `aws kafka get-bootstrap-brokers --cluster-arn <arn>` (CloudFormation does not return them for MSK Serverless) |
| `/pfp/dev/fraud-data/dynamodb/decisions-table`, `.../decisions-stream-arn`, `.../profiles-table` | `fraud-data` | scoring Lambda, investigation agent, portal |
| `/pfp/dev/fraud-data/s3/datalake-bucket`, `.../glue/database`, `.../athena/workgroup` | `fraud-data` | scoring Lambda (writes `decisions/`), portal and demos (Athena) |

### First-time setup order

A container-image Lambda can only be created when its image already exists:

1. `cloudformation-infra`: bootstrap (including this repository's pipeline roles and the permissions boundary) and `network`.
2. This repository: `fraud-base` (key, ECR, roles).
3. This repository: `fraud-data` (tables, data lake), then build and push the first image.
4. This repository: `fraud-agent`, and for a demo `fraud-streaming` (MSK) and then `fraud-processing` (Lambdas and the Kafka trigger).
5. From then on, a release builds one image per commit; the manual deploy jobs put the newest image on the Lambda functions.

### Infrastructure conventions

- MSK (`fraud-streaming`) and the portal's EKS cluster are created and removed on demand to control cost (see [COST.md](COST.md)).
- Stateful resources (S3, DynamoDB) use `DeletionPolicy: Retain`; prod stacks get termination protection.
- Never change `pfp-*` resources in the AWS console; change them through Git and the pipeline.

## 10. Container images

| Image | Repository | Runs on | Resource created by |
|---|---|---|---|
| `fraud-scoring` (scoring, simulator and investigation agent: one image, three commands) | `payment-fraud-platform` | AWS Lambda | `payment-fraud-platform/infra` (`fraud-processing`, `fraud-agent`) |
| `portal-app` | `risk-analytics-portal` | Amazon EKS | `risk-analytics-portal` (`portal-eks` and the Helm chart) |

Images are tagged with the commit SHA and never with `latest`.

## 11. Production differences (documented trade-offs)

This project keeps costs low. In a real bank the following would change, and the infrastructure templates are parameterised to support it:

| This project | Production bank setup |
|---|---|
| Near-real-time monitoring after the payment | Inline authorization scoring as well (synchronous API, < 100 ms) |
| One AWS account, environments separated by naming | Separate AWS account per environment (AWS Organizations / Control Tower) |
| Private EKS node, public EKS API endpoint, `port-forward` access | Private EKS API endpoint, internal load balancer, egress firewall for any approved internet access |
| Manual approval jobs in GitLab | Change ticket and CAB approval (e.g. ServiceNow), change windows |
| Single region | Multi-region disaster recovery with documented RTO/RPO |
| GitLab built-in scanners + Inspector | Enterprise tools (e.g. Wiz, Prisma Cloud, Checkmarx) |
| In-house rules + model | Often a vendor fraud platform plus consortium data, with formal model governance (e.g. SR 11-7) |
