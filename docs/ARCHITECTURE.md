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
| Infrastructure | `cloudformation-infra` repository: AWS CloudFormation | All AWS resources and permissions as code |
| CI/CD | GitLab CI/CD with OIDC, one pipeline per repository | Each repository tests, builds and deploys only what it owns |

## 3. Kafka design

| Topic | Key | Purpose |
|---|---|---|
| `payments.raw` | `card_id` | Incoming payments. Keying by card keeps each card's events in order, which velocity rules depend on |
| `payments.decisions` | `card_id` | Scoring results for downstream consumers |
| `payments.dlq` | `card_id` | Records that failed processing after retries |

- MSK Provisioned, 2 × `kafka.t3.small` brokers across 2 AZs (dev); 3 × `kafka.m5.large` defined for preprod and prod.
- IAM access control and TLS in transit; encryption at rest with a customer-managed KMS key.

## 4. Fraud scoring

**Rules engine** (each rule records why it fired, for auditability):

| Rule | Signal |
|---|---|
| Velocity | Many transactions for one card in a short window |
| Amount spike | Amount far above the customer's rolling average |
| Geo mismatch | Country differs from recent activity in an implausible time |
| New device | Payment from a device not seen for this card |
| High-risk merchant | Merchant category with elevated fraud rates |

**ML model:** XGBoost trained on simulator data, packaged into the Lambda container image.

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
| Read-only IAM role (defined in `cloudformation-infra`) | The agent cannot block cards, move money, contact customers, or change rules, even if the model were manipulated |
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

## 9. Three repositories

Infrastructure, backend and user interface are kept in **separate repositories with separate pipelines**, the way platform, application and analytics teams split responsibility in a bank.

| Repository | Contains | Never contains |
|---|---|---|
| `cloudformation-infra` | CloudFormation for **every** AWS resource and permission | Application code |
| `payment-fraud-platform` (this repository) | Backend code: simulator, scoring, investigation agent, ML; tests; Dockerfiles | CloudFormation, UI code, Helm |
| `risk-analytics-portal` | Streamlit portal for all risk use cases, its Dockerfile and Helm chart | CloudFormation, backend code |

The repositories share no code. The backend and the portal agree on the shape of the data through [DATA-CONTRACT.md](DATA-CONTRACT.md).

### What `cloudformation-infra` creates

| Product | Resources for this platform |
|---|---|
| `network` | VPC, private and public subnets, routing, S3 and DynamoDB gateway endpoints, optional interface endpoints (no NAT gateway) |
| `platform` | KMS keys, IAM roles (scoring, agent, portal pod, one GitLab OIDC deploy role per repository), security groups, SSM parameters, Bedrock Guardrail |
| `data` | S3 data lake, Glue catalog, Athena workgroup, DynamoDB tables (`decisions`, `profiles`, `investigations`), the Scoring and Agent Lambda functions with their MSK and DynamoDB Streams triggers |
| `observability` | SNS topics, EventBridge rules (including the security gate), CloudWatch alarms and dashboards, budget alerts |
| `streaming` | Amazon MSK cluster |
| `containers` | Amazon EKS cluster and node group, ECR repositories |

Each product has a reusable `template.yaml` and per-environment parameters, so the same template is deployed to dev, preprod and prod as a separate stack per product (`pfp-<env>-<product>`).

### What this repository's pipeline does

It never creates AWS resources. It tests and builds the backend, pushes its images to ECR, and updates the Lambda functions: `aws lambda update-function-code --image-uri <image>`, then publishes a version and moves the `live` alias.

### The contract with `cloudformation-infra`

`cloudformation-infra` writes the values the other repositories need to **SSM Parameter Store**; their pipelines read them. No repository hard-codes another's resource names or IDs.

| Parameter (example for dev) | Written by product | Read by |
|---|---|---|
| `/pfp/dev/containers/ecr/fraud-scoring` | `containers` | backend build job |
| `/pfp/dev/containers/ecr/fraud-investigation-agent` | `containers` | backend build job |
| `/pfp/dev/data/lambda/fraud-scoring` | `data` | backend deploy job |
| `/pfp/dev/data/lambda/fraud-investigation-agent` | `data` | backend deploy job |
| `/pfp/dev/streaming/msk/bootstrap-brokers` | `streaming` | Lambda environment, simulator |
| `/pfp/dev/data/dynamodb/decisions-table` | `data` | services at runtime |
| `/pfp/dev/containers/eks/cluster-name` | `containers` | portal deploy job |
| `/pfp/dev/containers/ecr/risk-analytics-portal` | `containers` | portal build job |

### First-time setup order

A container-image Lambda can only be created when its image already exists, so the first deployment follows this order:

1. `cloudformation-infra`: `network`, `platform`, `containers` (ECR repositories and EKS exist).
2. `payment-fraud-platform` and `risk-analytics-portal`: build and push the first images.
3. `cloudformation-infra`: `data`, `streaming`, `observability` (Lambda functions are created from those images).
4. From then on, releases are application-only: build, push, update the services.

When a change needs new infrastructure (for example a new DynamoDB table), the `cloudformation-infra` merge request is merged first, then the application merge request that uses it.

### Infrastructure conventions

- MSK and EKS are created and removed on demand to control cost (see [COST.md](COST.md)).
- Stateful resources (S3, DynamoDB) use `DeletionPolicy: Retain`, with termination protection in preprod and prod.

## 10. Container images

| Image | Repository | Runs on | Resource created by | Updated by |
|---|---|---|---|---|
| `fraud-scoring` | `payment-fraud-platform` | AWS Lambda | `cloudformation-infra` (`data`) | `update-function-code` + alias |
| `fraud-investigation-agent` | `payment-fraud-platform` | AWS Lambda | `cloudformation-infra` (`data`) | `update-function-code` + alias |
| `risk-analytics-portal` | `risk-analytics-portal` | Amazon EKS | `cloudformation-infra` (`containers`) | `helm upgrade` |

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
