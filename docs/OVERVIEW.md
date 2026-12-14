# Project Overview

A real-time payment fraud detection platform on AWS, shown in diagrams. Card payments stream through Kafka, are scored by fraud rules, an AI agent investigates the suspicious ones, and an analyst reads the decisions and reports in a portal. A machine-learning model is planned and marked that way below. Details are in [ARCHITECTURE.md](ARCHITECTURE.md); every document is listed in the [docs index](README.md).

AWS foundation (pipeline, permissions, network): [infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md).

> All data is synthetic. No real customer, card or account data is used anywhere in this project.

| | |
|---|---|
| Purpose | Portfolio project: event-driven fraud detection, banking-style delivery, AI investigation |
| AWS region | `us-east-1` |
| Environments | dev, preprod, prod, created and deleted on demand |
| Built so far | The AWS foundation; the fraud system (`fraud-base`, `fraud-data`, and on demand `fraud-streaming` and `fraud-processing`); the portal on EKS (`portal-base`, and on demand `portal-eks`); the AI investigation agent (`fraud-agent`). **Proven on 2026-12-11:** 1,000 payments scored in about a minute (922 approve, 43 review, 35 block). **Proven on 2026-12-13:** the portal on EKS read those decisions with a read-only role. The on-demand parts were then destroyed. **Proven on 2026-12-14:** the agent wrote its first reports in AWS and the portal shows them |
| Planned | XGBoost model beside the rules, alarms and analyst emails, starting the agent automatically |

---

## 1. The whole project at a glance

Three repositories, three pipelines, one AWS account. The platform repository holds guardrails and what everyone shares; each application team owns its own infrastructure and code. **Rule:** a resource belongs to the team that uses it, and moves to the platform repository only when a second team needs it.

```mermaid
flowchart LR
  PAY["Card payment<br/>(made-up data)"] --> K["Kafka<br/>carries payments"]
  K --> SC["Fraud scoring<br/>Lambda, 5 rules"]
  SC --> DEC[("Decisions<br/>DynamoDB, S3")]
  DEC --> POR["Portal<br/>web page on EKS"]
  DEC --> AG["AI agent<br/>explains why<br/>Claude on Bedrock"]
  AG --> POR
  POR --> PER["Analyst<br/>a person decides"]

  classDef mine fill:#d5ecea,stroke:#0d7a73,stroke-width:1px,color:#16232a
  classDef built fill:#ffffff,stroke:#0d7a73,color:#16232a
  classDef person fill:#f1efe8,stroke:#5f5e5a,color:#2c2c2a
  class K,SC,DEC,POR,AG mine
  class PAY,PER person
```

Green: built and proven.

### Who owns which part

```mermaid
flowchart TB
  subgraph platform["cloudformation-infra: platform team"]
    BOOT["Bootstrap<br/>OIDC, pipeline roles,<br/>permissions boundary"]
    CIT["CI templates ci-v2<br/>used by all 3 repos"]
    NET["Network<br/>VPC, subnets, endpoints"]
  end
  subgraph fraud["payment-fraud-platform: fraud team (this repo)"]
    FB["fraud-base<br/>KMS key, ECR, roles"]
    FD["fraud-data<br/>DynamoDB, S3, Athena"]
    FS["fraud-streaming<br/>MSK (Kafka)"]
    FP["fraud-processing<br/>scoring + simulator Lambdas"]
    AG["fraud-agent<br/>investigation agent Lambda"]
  end
  subgraph portal["risk-analytics-portal: portal team"]
    PB["portal-base<br/>ECR, read-only pod role"]
    EKS["portal-eks<br/>cluster, node, Helm app"]
  end
  platform --> fraud
  platform --> portal

  classDef built fill:#d5ecea,stroke:#0d7a73,color:#16232a
  classDef ondemand fill:#fff4e5,stroke:#b26b00,color:#4a2c00
  class BOOT,CIT,NET,FB,FD,PB,AG built
  class FS,FP,EKS ondemand
```

Green: always on, about $1 a month together. Orange: created only for a demo. Every stack publishes names and IDs to SSM Parameter Store; pipelines and services read them instead of hard-coding anything.

| Repository | Owns | Uses from the platform repository |
|---|---|---|
| `cloudformation-infra` | Bootstrap (pipeline roles, permissions boundary), CI templates, network | — |
| `payment-fraud-platform` (this one) | `infra/`: KMS key, MSK, DynamoDB, S3, Athena, Lambdas (scoring, simulator, investigation agent), ECR, roles, dashboard; backend code, tests, Dockerfiles | Network, its pipeline roles, the boundary, CI templates |
| `risk-analytics-portal` | `infra/`: EKS, ECR, read-only pod role (no KMS key: it stores no data); Streamlit portal, Dockerfile, Helm chart | Network, its pipeline roles, the boundary, CI templates |

---

## 2. What happens to one payment

### Where payments come from

**In a real bank**, nobody types payments into the fraud system. When a card is used, the bank's payment system (card authorization) handles it and, at the same moment, **publishes a copy of the payment as a message to Kafka**. The fraud system listens to Kafka. The payment system never waits for the fraud check, so the two are fully decoupled.

```mermaid
flowchart LR
  CARD["💳 Card used<br/>at a shop or online"] --> PSYS["Bank's payment system<br/>(card authorization)"]
  PSYS -->|"approves"| SHOP["Shop"]
  PSYS -->|"publishes a copy<br/>one message per payment"| K[("Kafka topic<br/>payments.raw<br/>the fraud system's inbox")]
  K --> SC["Fraud scoring"] --> OUT["APPROVE / REVIEW / BLOCK"]

  classDef bank fill:#ffffff,stroke:#8a9aa1,color:#16232a
  classDef fraudc fill:#eeedfe,stroke:#534ab7,color:#26215c
  class CARD,PSYS,SHOP bank
  class K,SC,OUT fraudc
```

**In this project**, there is no real bank, so the **simulator plays the payment system**. It creates synthetic payments and publishes them to Kafka exactly as a payment system would:

```mermaid
flowchart TB
  SIM["Simulator<br/>(plays the bank's payment system)"]
  SIM -->|"1. creates a payment (JSON)<br/>2. signs in to Kafka with IAM, TLS, port 9098<br/>3. sends it to payments.raw, key = card_id"| K[("Kafka<br/>payments.raw")]
  K -->|"4. AWS polls Kafka for new messages<br/>(event source mapping)"| SC["Scoring Lambda"]
  SC -->|"5. compares the payment with the card's history<br/>using the 5 fraud rules"| DEC["Decision<br/>APPROVE / REVIEW / BLOCK"]
  DEC --> STORE[("DynamoDB + S3")]
  DEC --> LIVE["Live feed and dashboard"]

  classDef fraudc fill:#eeedfe,stroke:#534ab7,color:#26215c
  classDef ok fill:#d5ecea,stroke:#0d7a73,color:#16232a
  class SIM,K,SC fraudc
  class DEC,STORE,LIVE ok
```

**One message** (real simulator output, `python -m pfp.simulator --count 1`):

```json
{
  "payment_id": "p-7-0000001",
  "card_id": "card-1027",
  "amount": 89.47,
  "currency": "USD",
  "merchant": "FreshMart",
  "merchant_category": "grocery",
  "country": "US",
  "device_id": "dev-346b",
  "channel": "in_store",
  "timestamp": "2026-01-05T08:00:03Z"
}
```

- **Kafka key = `card_id`**: all payments of one card stay in order, which the velocity rule ("5 payments in 10 minutes") depends on.
- Nobody calls the fraud system and it calls nobody: producers drop messages into Kafka and the scorer picks them up within milliseconds. That is what makes it **real-time and decoupled**.
- Every field is defined in [DATA-CONTRACT.md](DATA-CONTRACT.md).

| Role | In a real bank | In this project |
|---|---|---|
| Creates payments | Card authorization system | **Simulator** (synthetic data) |
| Carries them | Kafka | **MSK Serverless** (`fraud-streaming`) |
| Detects fraud | Fraud engine | **Scoring Lambda + 5 rules** |
| Stores results | Database and data lake | **DynamoDB + S3** (`fraud-data`) |
| Shows analysts | Case management tool | **Live feed, dashboard, portal** |

**Sending payments for a demo:** the simulator runs **inside AWS** as a small Lambda, because Kafka is in private subnets with no internet route and accepts only approved security groups. A pipeline button (`PAYMENT_COUNT=1000`, `PAYMENT_RATE=15` per second) sends 1,000 payments over about a minute while the live feed shows each decision as it is made. How it works: [WORKFLOW.md section 9](WORKFLOW.md#9-live-demo-sending-payments-and-watching-decisions).

### The full journey of one payment

```mermaid
sequenceDiagram
  autonumber
  participant SIM as Simulator
  participant K as MSK (Kafka)
  participant S as Scoring Lambda
  participant D as DynamoDB
  participant A as Investigation agent
  participant B as Claude (Bedrock)
  participant P as Portal (analyst)

  SIM->>K: card payment to payments.raw
  K->>S: batch of payments
  S->>D: read customer profile
  S->>S: five fraud rules
  S->>D: save decision (APPROVE / REVIEW / BLOCK)
  Note over A: someone starts the pipeline job
  A->>D: which REVIEW and BLOCK payments wait?
  loop at most 8 lookups per payment
    A->>B: the case so far
    B-->>A: look this up
    A->>D: read (this case only)
  end
  B-->>A: report with evidence
  A->>A: check the report
  A->>D: save it on the payment
  P->>D: read decisions and reports
  Note over P: a person decides
```

The agent **recommends; a person decides.** It can read the two fraud tables and write only its own report: it cannot change a decision, block cards, move money or contact customers. A run costs about 1 cent per payment. How it works: [ARCHITECTURE.md section 5](ARCHITECTURE.md#5-fraud-investigation-agent).

![AI investigation report for a $4.49 payment: likely fraud, with evidence and suggested next steps](images/ai-report-review.png)

---

## 3. How a payment is scored

```mermaid
flowchart LR
  PAY["Payment"] --> RULES["Rules<br/>velocity, amount spike,<br/>geo mismatch, new device,<br/>high-risk merchant"]
  PAY -.-> ML["XGBoost model<br/>(planned)"]
  RULES --> RISK["Risk score<br/>0.00 to 1.00"]
  ML -.-> RISK
  RISK -- "below 0.40" --> OK["APPROVE"]
  RISK -- "0.40 to 0.80" --> REV["REVIEW<br/>a person checks"]
  RISK -- "0.80 and above" --> BLK["BLOCK<br/>marked as fraud"]

  classDef ok fill:#d5ecea,stroke:#0d7a73,color:#16232a
  classDef warn fill:#f6e6cc,stroke:#a5620a,color:#16232a
  classDef bad fill:#f6dcd9,stroke:#b3372f,color:#16232a
  class OK ok
  class REV warn
  class BLK bad
```

Every decision stores the risk score and the rules that fired, so each outcome can be explained.

---

## 4. How each repository delivers

```mermaid
flowchart TB
  subgraph infra["cloudformation-infra pipeline"]
    I1["validate templates"] --> I2["shared stacks<br/>network"]
  end
  subgraph back["payment-fraud-platform pipeline"]
    B1["lint, tests,<br/>cfn-lint, scans"] --> B0["infra: own stacks<br/>key, MSK, data"] --> B2["build images,<br/>push to ECR"] --> B3["update Lambdas,<br/>move live alias"]
  end
  subgraph ui["risk-analytics-portal pipeline"]
    U1["lint, tests,<br/>Helm lint"] --> U0["infra: own stacks<br/>pod role, EKS"] --> U2["build image,<br/>push to ECR"] --> U3["helm upgrade<br/>on EKS"]
  end
  I2 -. "SSM: subnets, endpoints" .-> B0
  I2 -. "SSM: subnets, endpoints" .-> U0
```

All three log in to AWS with their own GitLab OIDC role (no stored AWS keys), deploy only their own stacks with the same shared CI templates (change set, safety check, approvals), and can only create IAM roles that carry the permissions boundary. Images are tagged with the commit SHA and promoted unchanged from dev to prod. See [WORKFLOW.md](WORKFLOW.md).

---

## 5. Environments

| Environment | Purpose | Deploy | Now |
|---|---|---|---|
| dev | Daily development | Automatic on merge to `main` | Network running |
| preprod | Production-like rehearsal | Manual approval, after dev | Created on demand |
| prod | Live demo system | Manual approval, after preprod; termination protection | Created on demand |

Expensive parts (MSK, EKS) are created only while needed and deleted afterwards. See [COST.md](COST.md).

---

## 6. Progress

| Area | Status |
|---|---|
| Design: architecture, data contract, workflow | Done |
| Repositories, branch protection, CI checks | Done |
| AWS access with GitLab OIDC (bootstrap) | Done |
| Infrastructure pipeline: deploy, approval, destroy, safety checks | Done |
| Network product (VPC, subnets, gateway endpoints) in dev | Done |
| Interface VPC endpoints (off by default, tested) | Done |
| Final architecture: platform repository + app-owned infrastructure | Done |
| Shared CI templates (`ci-v1`; `ci-v2` adds `CAPABILITIES` for stacks that create IAM roles) | Done |
| Bootstrap: permissions boundary and this repository's pipeline roles (CI/CD variables set) | Done |
| Step 14: `fraud-base` (KMS, ECR, security groups, scoring role), deployed in dev | Done |
| Step 15: `fraud-streaming` (MSK Serverless, on demand): ▶ deploy, ■ destroy; proven in dev, then deleted | Done |
| Step 16: backend code: fraud rules, simulator, scoring handler (27 tests); scoring image built by the pipeline, scan clean | Done |
| Step 17: `fraud-data` and `fraud-processing`; live demo of 1,000 payments end to end (MVP), run with pipeline buttons ([runbook](WORKFLOW.md#running-a-demo-session-dev-about-1-per-hour)) | Done |
| Step 18: the risk analytics portal on EKS: pod role, Streamlit page, cluster on demand, Helm chart; read the 1,000 decisions live on 2026-12-13 | Done |
| Step 19: the fraud investigation agent (Claude on Bedrock): code, Lambda with a narrow role, reports in the portal; first reports on 2026-12-14 | Done |
| Later: XGBoost model, alarms and analyst emails, starting the agent automatically, measuring the agent on normal payments | Planned |

Step-by-step infrastructure progress: [deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md#progress).
