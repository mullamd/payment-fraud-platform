# Architecture

Real-time payment fraud detection platform on AWS. Card payments stream through Kafka, are scored in milliseconds by a serverless rules + ML engine, and blocked payments are escalated to analysts with an AI-generated case summary.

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
    DDB -- DynamoDB Streams --> ALERT[Alert Lambda]
    ALERT --> BR[Amazon Bedrock<br/>case summary]
    ALERT --> SNS[SNS<br/>analyst email]
    UI[Streamlit UI on EKS] --> DDB
    UI --> S3
    UI --> BR
```

## 2. Components

| Component | Technology | Responsibility |
|---|---|---|
| Transaction simulator | Python producer | Generates synthetic card payments (normal traffic + injected fraud patterns) |
| Event streaming | Amazon MSK (Kafka), IAM auth, TLS | Durable, ordered stream of payments; topics `payments.raw`, `payments.decisions`, `payments.dlq` |
| Fraud scoring | AWS Lambda (container image), MSK event source mapping | Applies rules and the XGBoost model; returns `APPROVE` / `REVIEW` / `BLOCK` |
| Decision store | Amazon DynamoDB (on-demand, Streams enabled) | Live decisions and customer behaviour profiles |
| Analytics store | Amazon S3 + AWS Glue Data Catalog + Amazon Athena | Partitioned decision history for SQL analytics |
| Alerting | Alert Lambda, Amazon SNS | On `BLOCK`: generate case summary, notify analysts |
| GenAI | Amazon Bedrock (Claude) | Text-to-SQL for analysts, case summaries, daily briefing |
| Analyst UI | Python Streamlit on Amazon EKS, deployed with Helm | Live feed, dashboards, drill-down, "Ask AI" panel |
| Image registry | Amazon ECR + Amazon Inspector | Stores the three container images; vulnerability scanning |
| Infrastructure | AWS CloudFormation (one root stack + nested stacks) | All AWS resources as code |
| CI/CD | GitLab CI/CD with OIDC | Build, scan, deploy, verify, promote |

## 3. Kafka design

| Topic | Key | Purpose |
|---|---|---|
| `payments.raw` | `card_id` | Incoming payments. Keying by card keeps each card's events in order, which velocity rules depend on |
| `payments.decisions` | `card_id` | Scoring results for downstream consumers |
| `payments.dlq` | `card_id` | Records that failed processing after retries |

- MSK Provisioned, 2 × `kafka.t3.small` brokers across 2 AZs (dev/SIT); 3 × `kafka.m5.large` defined for pre-prod/prod.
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

**Decision:** rules and model score are combined into `APPROVE`, `REVIEW`, or `BLOCK`. Every decision stores the rules fired, the model score, and the model version.

**Customer profiles** (rolling average amount, last country, recent devices, recent timestamps) live in DynamoDB and are updated per transaction.

## 5. GenAI with Amazon Bedrock

| Feature | How it works | Guardrails |
|---|---|---|
| Ask AI (text-to-SQL) | Analyst asks a question in plain English; Bedrock writes Athena SQL; result shown as table/chart | `SELECT` only, allow-listed tables, forced `LIMIT`, read-only Athena workgroup with a bytes-scanned cap |
| Case summaries | For each `BLOCK`, Bedrock explains the decision in analyst language | Input limited to the decision record; output stored with the case |
| Daily briefing | One-click summary of the day's fraud trends | Uses pre-aggregated metrics, not raw records |

The Bedrock model ID is a parameter so a smaller, cheaper model can be used where quality allows.

## 6. Network and cost-aware design

- MSK and the Scoring Lambda run in **private subnets** (the Lambda must be in the VPC to reach MSK).
- The Scoring Lambda only talks to DynamoDB and S3, both through **free gateway endpoints**, so no NAT gateway or paid interface endpoints are needed.
- The Alert Lambda runs **outside the VPC** and handles SNS and Bedrock calls. It is triggered by DynamoDB Streams, which decouples alerting from scoring.
- The Streamlit UI is reached with `kubectl port-forward` for demos, avoiding a load balancer.

## 7. Security

- No long-lived credentials: GitLab authenticates to AWS with **OIDC**; the EKS pod uses **EKS Pod Identity**.
- One least-privilege IAM role per component (scoring, alerting, UI, pipeline).
- Encryption at rest with KMS for S3, DynamoDB, MSK, SNS, and CloudWatch Logs; TLS in transit.
- Images scanned by Amazon Inspector; deployments are blocked on critical vulnerabilities (see [WORKFLOW.md](WORKFLOW.md)).
- Synthetic data only.

## 8. Infrastructure layout

One CloudFormation **root stack per environment** (`pfp-dev`, `pfp-sit`, `pfp-preprod`, `pfp-prod`) composed of nested stacks:

```
infra/
├── bootstrap/bootstrap.yaml      # one-time: GitLab OIDC role + artifact bucket
├── main.yaml                     # root stack
├── nested/
│   ├── network.yaml              # VPC, subnets, gateway endpoints
│   ├── security.yaml             # KMS, security groups, IAM roles
│   ├── data.yaml                 # S3, Glue, Athena, DynamoDB
│   ├── registry.yaml             # ECR repositories + lifecycle policies
│   ├── msk.yaml                  # MSK cluster        (EnableStreaming)
│   ├── eks.yaml                  # EKS + node group   (EnableEks)
│   ├── fraud-scoring.yaml        # Scoring Lambda     (EnableStreaming)
│   ├── fraud-alerting.yaml       # Alert Lambda + SNS
│   └── observability.yaml        # dashboards, alarms, budget
├── parameters/{dev,sit,preprod,prod}.json
└── policies/                     # cfn-guard rules
```

- `EnableStreaming` and `EnableEks` are CloudFormation **Conditions** used to create or remove MSK and EKS on demand (see [COST.md](COST.md)).
- Stateful resources (S3, DynamoDB) use `DeletionPolicy: Retain`; the root stack has termination protection in pre-prod and prod.
- Nested stacks pass values through outputs (`!GetAtt Network.Outputs.VpcId`), so there are no cross-stack exports to manage.

## 9. Container images

| Image | Runs on | Deployed by |
|---|---|---|
| `fraud-scoring` | AWS Lambda | CloudFormation (image tag parameter) |
| `fraud-alert` | AWS Lambda | CloudFormation (image tag parameter) |
| `fraud-analytics-ui` | Amazon EKS | Helm chart `helm/fraud-analytics-ui` |

Images are tagged with the commit SHA and never with `latest`.

## 10. Production differences (documented trade-offs)

This project keeps costs low. In a real bank the following would change, and the templates are parameterised to support it:

| This project | Production bank setup |
|---|---|
| One AWS account, environments separated by naming | Separate AWS account per environment (AWS Organizations / Control Tower) |
| Public subnet for the EKS node, `port-forward` access | Private EKS endpoint, private nodes, internal load balancer, egress firewall |
| Manual approval jobs in GitLab | Change ticket and CAB approval (e.g. ServiceNow), change windows |
| Single region | Multi-region disaster recovery with documented RTO/RPO |
| GitLab built-in scanners + Inspector | Enterprise tools (e.g. Wiz, Prisma Cloud, Checkmarx) |
