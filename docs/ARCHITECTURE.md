# Architecture

Real-time payment fraud detection platform on AWS. Card payments stream through Kafka, are scored in milliseconds by a serverless rules + ML engine, and suspicious payments are investigated by an AI agent whose findings an analyst reviews in the risk analytics portal.

> All data is synthetic. No real customer, card, or account data is used anywhere in this project.

## 1. High-level flow

```mermaid
flowchart LR
    SIM[Transaction simulator] --> RAW[(MSK topic<br/>payments.raw)]
    RAW --> SCORE[Scoring Lambda<br/>rules + XGBoost]
    SCORE --> DEC[(MSK topic<br/>payments.decisions)]
    SCORE --> DDB[(DynamoDB<br/>decisions + profiles)]
    SCORE --> S3[(S3 data lake<br/>Glue + Athena)]
    SCORE -. failures .-> DLQ[(MSK topic<br/>payments.dlq)]
    DDB -- DynamoDB Streams<br/>REVIEW / BLOCK --> AGENT[Fraud Investigation Agent<br/>Lambda + Bedrock]
    AGENT -- read-only tools --> DDB
    AGENT -- read-only tools --> S3
    AGENT --> INV[(DynamoDB<br/>investigations)]
    AGENT --> SNS[SNS<br/>analyst email]
    PORTAL[risk-analytics-portal<br/>Streamlit on EKS] --> DDB
    PORTAL --> INV
    PORTAL --> S3
```

## 2. Components

| Component | Technology | Responsibility |
|---|---|---|
| Transaction simulator | Python producer | Generates synthetic card payments (normal traffic + injected fraud patterns) |
| Event streaming | Amazon MSK (Kafka), IAM auth, TLS | Durable, ordered stream of payments; topics `payments.raw`, `payments.decisions`, `payments.dlq` |
| Fraud scoring | AWS Lambda (container image), MSK event source mapping | Applies rules and the XGBoost model; returns `APPROVE` / `REVIEW` / `BLOCK` |
| Decision store | Amazon DynamoDB (on-demand, Streams enabled) | Live decisions and customer behaviour profiles |
| Analytics store | Amazon S3 + AWS Glue Data Catalog + Amazon Athena | Partitioned decision history for SQL analytics |
| Fraud Investigation Agent | AWS Lambda + Amazon Bedrock (Claude, tool use) + Bedrock Guardrails | Investigates `REVIEW` / `BLOCK` cases with read-only tools, writes an evidence-based report, notifies analysts |
| Analyst portal | `risk-analytics-portal` repository: Streamlit on Amazon EKS | Live feed, dashboards, agent reports, analyst decisions, "Ask AI" |
| Image registry | Amazon ECR + Amazon Inspector | Stores container images; vulnerability scanning |
| Infrastructure | AWS CloudFormation: shared foundation in `cloudformation-infra`, app infrastructure in each app repository's `infra/` | All AWS resources and permissions as code, owned by the team that uses them |
| CI/CD | GitLab CI/CD with OIDC, one pipeline per repository | Each repository tests, builds and deploys only what it owns |

## 3. Kafka design

| Topic | Key | Purpose |
|---|---|---|
| `payments.raw` | `card_id` | Incoming payments. Keying by card keeps each card's events in order, which velocity rules depend on |
| `payments.decisions` | `card_id` | Scoring results for downstream consumers |
| `payments.dlq` | `card_id` | Records that failed processing after retries |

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

**ML model (after the MVP):** XGBoost trained on simulator data, packaged into the Lambda container image.

**Decision:** rules and model score are combined into a risk score and mapped to `APPROVE` (< 0.40), `REVIEW` (0.40–0.80) or `BLOCK` (≥ 0.80). Every decision stores the rules fired, the model score, and the model version.

**Customer profiles** (rolling average amount, last country, recent devices, recent timestamps) live in DynamoDB and are updated per transaction.

This is **near-real-time monitoring**: payments are scored just after they are published to Kafka. Inline authorization scoring (a synchronous API that the payment waits for) can reuse the same rules and model and is a possible future extension.

## 5. Fraud Investigation Agent

For every `REVIEW` or `BLOCK` decision, an AI agent investigates the case the way an analyst would: it gathers evidence with tools, reasons over it, and writes a structured report. **The agent recommends; a human decides.**

### Investigation loop

1. A DynamoDB Stream event for a `REVIEW` / `BLOCK` decision triggers the agent Lambda.
2. Claude (Bedrock Converse API with tool use) decides which evidence it needs.
3. The Lambda runs the requested tool, logs the call, and returns the result.
4. Steps 2–3 repeat (maximum 8 tool calls) until Claude has enough evidence.
5. The final report passes a Bedrock Guardrail check, is saved to the `investigations` table, and SNS emails the analyst that the case is ready.

### Tools (all read-only)

| Tool | Answers | Source |
|---|---|---|
| `get_case(payment_id)` | The flagged payment, score, rules fired | DynamoDB `decisions` |
| `get_customer_profile(card_id)` | Normal behaviour: home country, average amount, devices | DynamoDB `profiles` |
| `get_recent_activity(card_id, hours)` | Recent payments and declines on the card | DynamoDB `decisions` |
| `get_customer_history(card_id, days)` | Longer history of countries, merchants, amounts | Athena |
| `find_linked_entities(device_id or card_id)` | Other cards sharing the same device (fraud rings, card testing) | Athena |
| `get_merchant_profile(merchant)` | Merchant fraud rate, age, category | Athena |
| `query_similar_cases(pattern)` | Similar past cases and how analysts decided them | Athena + `investigations` |

### Report

Structured JSON: `verdict` (`LIKELY_FRAUD` / `LIKELY_LEGIT` / `NEEDS_MORE_INFO`), `confidence`, `evidence[]`, `recommended_actions[]`, `tools_used[]`. See [DATA-CONTRACT.md](DATA-CONTRACT.md).

### Safety controls

| Control | Purpose |
|---|---|
| Read-only IAM role (defined in this repository's `infra/`, inside the permissions boundary) | The agent cannot block cards, move money, contact customers, or change rules, even if the model were manipulated |
| Payment fields treated as untrusted data | Defends against prompt injection hidden in fields such as merchant names |
| Bedrock Guardrails, max 8 tool calls, token cap, timeout | Keeps the agent on task and bounded |
| Every prompt, tool call, result and verdict logged | Complete audit trail |
| Analyst feedback stored (confirmed fraud / false positive) | Measures agent accuracy; labels for retraining the model |
| Runs only on `REVIEW` / `BLOCK`, daily case cap (default 10 in dev), Haiku-class model by default | Cost control; model ID and cap are parameters |

## 6. Other GenAI features (risk-analytics-portal)

| Feature | How it works | Guardrails |
|---|---|---|
| Ask AI (text-to-SQL) | Analyst asks a question in plain English; Bedrock writes Athena SQL; result shown as table/chart | `SELECT` only, allow-listed tables, forced `LIMIT`, read-only Athena workgroup with a bytes-scanned cap |
| Ask the agent | Follow-up questions on an investigation report | Same read-only tools and limits as the agent |
| Daily briefing | One-click summary of the day's fraud trends | Uses pre-aggregated metrics, not raw records |

## 7. Network and cost-aware design

- **No NAT gateway, no internet from private subnets.** Private resources reach AWS services only through VPC endpoints.
- MSK and the Scoring Lambda run in **private subnets** (the Lambda must be in the VPC to reach MSK). The Lambda reaches DynamoDB and S3 through **free gateway endpoints**. The MSK trigger (event source mapping) runs in the VPC and needs the `lambda` and `sts` **interface endpoints**.
- The **EKS worker node runs in a private subnet**. It pulls images only from ECR and joins the cluster through interface endpoints: `ecr.api`, `ecr.dkr`, `ec2`, `eks`, `eks-auth`, `sts`, `logs`, plus the S3 gateway endpoint for image layers. The portal also uses `athena`, `glue` and `bedrock-runtime` endpoints.
- Interface endpoints cost about $0.01 per hour each per Availability Zone, so they are created only while MSK and EKS run (one AZ in dev, two in preprod and prod).
- The Investigation Agent runs **outside the VPC** and reaches Bedrock, Athena, DynamoDB and SNS directly, so it needs no endpoints. It is protected by its read-only IAM role and is triggered by DynamoDB Streams, which decouples investigation from scoring.
- The portal is reached with `kubectl port-forward` for demos, avoiding a load balancer.

## 8. Security

- No long-lived credentials: GitLab authenticates to AWS with **OIDC**; the portal pod uses **EKS Pod Identity**.
- One least-privilege IAM role per component (scoring, agent, portal, each pipeline).
- Encryption at rest with KMS for S3, DynamoDB, MSK, SNS, and CloudWatch Logs; TLS in transit.
- Images scanned by Amazon Inspector; deployments are blocked on critical vulnerabilities (see [WORKFLOW.md](WORKFLOW.md)).
- Synthetic data only.

## 9. Three repositories and who owns what

Infrastructure, backend and user interface live in **separate repositories with separate pipelines**, the way platform, application and analytics teams split responsibility in a bank. Each application team **owns its own infrastructure**; the platform repository owns only guardrails and what everyone shares.

**Ownership rule:** a resource belongs to the team that uses it. It moves to the platform repository only when two or more teams need it. Guardrails (pipeline roles, the permissions boundary) always stay with the platform team.

| Repository | Owns | Uses from the platform repository |
|---|---|---|
| `cloudformation-infra` (platform team) | Bootstrap: GitLab OIDC provider, a deploy and execution role per repository, the permissions boundary. Shared CI templates (`ci/`, versioned tags, this repository pins `ci-v2`). Network: VPC, subnets, endpoints | — |
| `payment-fraud-platform` (this repository, fraud team) | `infra/`: KMS key, MSK, DynamoDB, S3, Glue, Athena, scoring and agent Lambdas, ECR repositories, roles, security groups, Bedrock Guardrail, alarms. Backend code: simulator, scoring, investigation agent, ML; tests; Dockerfiles | Network, its pipeline roles, the boundary, CI templates |
| `risk-analytics-portal` (portal team) | `infra/`: KMS key, EKS cluster and node group, ECR repository, portal pod role (read-only on fraud data). Streamlit portal, Dockerfile, Helm chart | Network, its pipeline roles, the boundary, CI templates |

The repositories share no application code. The backend and the portal agree on the shape of the data through [DATA-CONTRACT.md](DATA-CONTRACT.md). EKS belongs to the portal because it is the only workload on Kubernetes; MSK belongs to this repository because only the fraud services use Kafka. Either would move to the platform repository if a second team needed it.

### What this repository's `infra/` creates

Each stack is `pfp-<env>-<product>`, deployed with the shared CI templates (change set, safety check, approvals, destroy jobs).

| Product | Resources | Lifetime |
|---|---|---|
| `fraud-base` | **Deployed in dev (Step 14):** KMS key, ECR repository `fraud-scoring`, IAM role for the scoring Lambda (inside the permissions boundary), security groups for the Lambda and MSK (MSK accepts port 9098 only from the Lambda's group). **Added in Step 17c:** the simulator Lambda's role (Kafka write-only, on `payments.raw` only) and security group (outbound only to MSK on 9098); MSK also accepts 9098 from the simulator and from its own group (the Lambda Kafka trigger's pollers use the cluster's group); the scoring role may batch-write decisions and look up the brokers, and no longer writes to Kafka. **Added with the agent, after the MVP:** ECR repository `fraud-investigation-agent`, the agent's role, Bedrock Guardrail | Always on (about $1 per month for the key) |
| `fraud-streaming` | Amazon **MSK Serverless** cluster `pfp-<env>-fraud-stream`: IAM sign-in only (port 9098), private subnets, reachable only through the MSK security group from `fraud-base`. Encrypted at rest with an AWS-owned key (MSK Serverless has no customer-key setting; the fraud key protects what we keep, in DynamoDB and S3) and always TLS in transit | On demand, about $0.75 per hour: the dev deploy is a manual ▶ button, the dev destroy is one click on ■ (the environment's stop action). MSK creates its own VPC endpoint in our subnets (tagged `AWSMSKManaged=true`) with the execution role's permissions; the platform allows exactly that, scoped by the tag. Proven in dev on 2026-12-10 (test cost about $0.25) |
| `fraud-data` | DynamoDB `pfp-<env>-fraud-decisions` (key `payment_id`, index `card-decided` on `card_id` + `decided_at`, stream for the agent) and `pfp-<env>-fraud-profiles` (key `card_id`): on-demand, fraud KMS key, point-in-time recovery, deletion protection in prod. S3 data lake `pfp-<env>-fraud-datalake-<account-id>` (fraud KMS key with a bucket key, public access blocked, TLS-only policy, `athena-results/` kept 7 days). Glue table `pfp_<env>_fraud.decisions` with partition projection on `dt` (no crawler). Athena workgroup `pfp-<env>-fraud-analytics` with a 1 GB per-query scan limit. The `investigations` table comes with the agent; the Lambda functions and their triggers are in `fraud-processing` | Always on, about $0 when idle. Holds data: destroy needs typed confirmation and an empty bucket |
| `fraud-processing` | **Step 17c.** Scoring Lambda `pfp-<env>-fraud-scoring` (container image, private subnets, saves decisions to `fraud-data`) with its **Kafka trigger** on `payments.raw` (provisioned mode, 1 poller, batches of up to 100, starts at the oldest message, consumer group `pfp-<env>-fraud-scoring`). Simulator Lambda `pfp-<env>-fraud-simulator` (same image, command `simulator_handler.handler`). Log groups kept 7 days, decision counts from the logs (metric filters), dashboard `pfp-<env>-fraud-live`. The deploy job looks up the newest image and the session's Kafka brokers and passes them as parameters | On demand with `fraud-streaming`, about $0.20 per hour on top of Kafka. No data: one-click destroy (before `fraud-streaming`) |
| `fraud-observability` (after the MVP) | SNS topics, EventBridge rules including the security gate, CloudWatch alarms and dashboard | Always on (cents) |

The portal's read access is granted here: the fraud key policy and table permissions allow the portal pod role to decrypt and read.

### What this repository's pipeline does

```
validate ─► infra ─► build ─► scan ─► deploy ─► verify ─► notify
            its own   2 images  Inspector  update Lambda code,
            stacks    to ECR    + gate     publish version,
            (ci-v2)                         move "live" alias
```

It signs in with its own OIDC role, may change only `pfp-*-fraud-*` stacks, and may create IAM roles only if they carry the permissions boundary. Stacks that create named IAM roles (like `fraud-base`) set `CAPABILITIES: CAPABILITY_NAMED_IAM` on their deploy jobs, supported by the shared templates from `ci-v2`. Infrastructure and code that belong together change in one merge request.

### The SSM contract

Every stack writes the names and IDs others need to **SSM Parameter Store**; pipelines and services read them. No repository hard-codes another's resource names or IDs.

| Parameter (example for dev) | Written by | Read by |
|---|---|---|
| `/pfp/dev/network/private-subnet-ids`, `/pfp/dev/network/endpoint-security-group-id` | `cloudformation-infra` (`network`) | `fraud-base`, `fraud-streaming`, `fraud-data`, portal EKS |
| `/pfp/dev/fraud-base/ecr/fraud-scoring` (`.../fraud-investigation-agent` later) | `fraud-base` | backend build job |
| `/pfp/dev/fraud-base/sg/scoring`, `.../sg/msk`, `.../iam/scoring-role-arn` | `fraud-base` | `fraud-streaming`, `fraud-processing` |
| `/pfp/dev/fraud-base/sg/simulator`, `.../iam/simulator-role-arn` | `fraud-base` | `fraud-processing` (simulator Lambda) |
| `/pfp/dev/fraud-base/kms/key-arn` | `fraud-base` | `fraud-streaming`, `fraud-data`, portal pod role grant |
| `/pfp/dev/fraud-streaming/msk/cluster-arn`, `.../msk/cluster-name` | `fraud-streaming` | scoring Lambda's Kafka trigger (ARN only); the simulator gets the broker addresses with `aws kafka get-bootstrap-brokers --cluster-arn <arn>` (CloudFormation does not return them for MSK Serverless) |
| `/pfp/dev/fraud-data/lambda/fraud-scoring`, `.../fraud-investigation-agent` | `fraud-data` | backend deploy job |
| `/pfp/dev/fraud-data/dynamodb/decisions-table`, `.../decisions-stream-arn`, `.../profiles-table` | `fraud-data` | scoring Lambda, investigation agent (stream), portal |
| `/pfp/dev/fraud-data/s3/datalake-bucket`, `.../glue/database`, `.../athena/workgroup` | `fraud-data` | scoring Lambda (writes `decisions/`), portal and demos (Athena) |

### First-time setup order

A container-image Lambda can only be created when its image already exists:

1. `cloudformation-infra`: bootstrap (including this repository's pipeline roles and the permissions boundary) and `network`.
2. This repository: `fraud-base` (key, ECR, roles).
3. This repository: build and push the first two images.
4. This repository: `fraud-streaming` (MSK, on demand) and `fraud-data` (tables, Lambda functions created from those images).
5. From then on, a release is usually code only: build, push, update the Lambda functions. When a change needs new infrastructure, both go in the same merge request: the `infra` stage runs before `deploy`.

### Infrastructure conventions

- MSK (`fraud-streaming`) and the portal's EKS cluster are created and removed on demand to control cost (see [COST.md](COST.md)).
- Stateful resources (S3, DynamoDB) use `DeletionPolicy: Retain`; prod stacks get termination protection.
- Never change `pfp-*` resources in the AWS console; change them through Git and the pipeline.

## 10. Container images

| Image | Repository | Runs on | Resource created by | Updated by |
|---|---|---|---|---|
| `fraud-scoring` | `payment-fraud-platform` | AWS Lambda | `payment-fraud-platform/infra` (`fraud-data`) | `update-function-code` + alias |
| `fraud-investigation-agent` | `payment-fraud-platform` | AWS Lambda | `payment-fraud-platform/infra` (`fraud-data`) | `update-function-code` + alias |
| `risk-analytics-portal` | `risk-analytics-portal` | Amazon EKS | `risk-analytics-portal/infra` (EKS) | `helm upgrade` |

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
