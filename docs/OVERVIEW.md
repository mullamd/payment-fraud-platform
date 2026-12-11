# Project Overview

A real-time payment fraud detection platform on AWS, shown in diagrams. Card payments stream through Kafka, are scored by rules and a machine-learning model, and suspicious payments are investigated by an AI agent whose report an analyst reviews. Details are in [ARCHITECTURE.md](ARCHITECTURE.md); every document is listed in the [docs index](README.md).

AWS foundation (pipeline, permissions, network): [infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md).

> All data is synthetic. No real customer, card or account data is used anywhere in this project.

| | |
|---|---|
| Purpose | Portfolio project: event-driven fraud detection, AI investigation, banking-style delivery |
| AWS region | `us-east-1` |
| Environments | dev, preprod, prod, created and deleted on demand |
| Built so far | AWS foundation: GitLab OIDC access, safe deploy pipeline, network with endpoints, shared CI templates (`ci-v2`), permissions boundary, this team's own pipeline roles (`pfp-bootstrap-fraud`), and this repository's first stack, `fraud-base` (KMS key, ECR, security groups, scoring role), deployed in dev by the fraud team's own role; `fraud-streaming` (MSK Serverless) proven in dev and deleted again: it runs only while testing; the fraud rules, simulator and scoring Lambda image (in ECR, built by the pipeline); `fraud-data` (DynamoDB, S3, Athena, always on) and `fraud-processing` (scoring Lambda with its Kafka trigger, simulator Lambda, dashboard, on demand). **MVP proven on 2026-12-11:** 1,000 payments sent from a pipeline button, scored in about a minute (922 approve, 43 review, 35 block), saved and queried with Athena, then the on-demand stacks destroyed |
| Next | Step 18: the risk analytics portal on EKS (`risk-analytics-portal`) |

---

## 1. The whole project at a glance

Three repositories, three pipelines, one AWS account. The platform repository holds guardrails and what everyone shares; each application team owns its own infrastructure and code. **Rule:** a resource belongs to the team that uses it, and moves to the platform repository only when a second team needs it.

```mermaid
flowchart TB
  subgraph platform["cloudformation-infra: platform team"]
    BOOT["Bootstrap<br/>OIDC, pipeline roles,<br/>permissions boundary"]
    CIT["CI templates ci-v2<br/>used by all 3 repos"]
    NET["Network<br/>VPC, subnets, endpoints"]
  end
  subgraph fraud["payment-fraud-platform: fraud team (this repo)"]
    FB["fraud-base<br/>KMS key, ECR, roles"]
    FS["fraud-streaming<br/>MSK, on demand (proven, off)"]
    FD["fraud-data<br/>DynamoDB, S3, Athena,<br/>scoring + agent Lambdas"]
  end
  subgraph portal["risk-analytics-portal: portal team"]
    PB["KMS key, ECR,<br/>pod role (reads fraud data)"]
    EKS["EKS + node group<br/>on demand"]
  end
  platform --> fraud
  platform --> portal

  classDef built fill:#d5ecea,stroke:#0d7a73,color:#16232a
  classDef planned fill:#ffffff,stroke:#8a9aa1,stroke-dasharray:5 4,color:#4a5d66
  class BOOT,CIT,NET,FB built
  class FS,FD,PB,EKS planned
```

Green: built. Dashed: designed, not built yet. Every stack publishes names and IDs to SSM Parameter Store; pipelines and services read them instead of hard-coding anything.

| Repository | Owns | Uses from the platform repository |
|---|---|---|
| `cloudformation-infra` | Bootstrap (pipeline roles, permissions boundary), CI templates, network | — |
| `payment-fraud-platform` (this one) | `infra/`: KMS key, MSK, DynamoDB, S3, Athena, Lambdas, ECR, roles; backend code, tests, Dockerfiles | Network, its pipeline roles, the boundary, CI templates |
| `risk-analytics-portal` | `infra/`: KMS key, EKS, ECR, pod role; Streamlit portal, Dockerfile, Helm chart | Network, its pipeline roles, the boundary, CI templates |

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
  participant A as Investigation Agent
  participant B as Bedrock (Claude)
  participant P as Portal (analyst)

  SIM->>K: card payment to payments.raw
  K->>S: batch of payments
  S->>D: read customer profile
  S->>S: rules (+ XGBoost after the MVP)
  S->>D: save decision (APPROVE / REVIEW / BLOCK)
  S->>K: result to payments.decisions
  D-->>A: stream event (REVIEW or BLOCK only)
  loop up to 8 read-only tool calls
    A->>B: what evidence is needed?
    B-->>A: call a tool
    A->>D: fetch evidence
  end
  A->>D: save investigation report
  A-->>P: email: case ready
  P->>D: analyst reads report and decides
```

The agent **recommends; a person decides.** It has read-only access and cannot block cards, move money or contact customers.

---

## 3. How a payment is scored

```mermaid
flowchart LR
  PAY["Payment"] --> RULES["Rules<br/>velocity, amount spike,<br/>geo mismatch, new device,<br/>high-risk merchant"]
  PAY -.-> ML["XGBoost model<br/>(after the MVP)"]
  RULES --> RISK["Risk score<br/>0.00 to 1.00"]
  ML --> RISK
  RISK -- "below 0.40" --> OK["APPROVE"]
  RISK -- "0.40 to 0.80" --> REV["REVIEW<br/>agent investigates"]
  RISK -- "0.80 and above" --> BLK["BLOCK<br/>agent investigates"]

  classDef ok fill:#d5ecea,stroke:#0d7a73,color:#16232a
  classDef warn fill:#f6e6cc,stroke:#a5620a,color:#16232a
  classDef bad fill:#f6dcd9,stroke:#b3372f,color:#16232a
  class OK ok
  class REV warn
  class BLK bad
```

Every decision stores the rules that fired, the model score and the model version, so each outcome can be explained.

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
    U1["lint, tests,<br/>Helm lint"] --> U0["infra: own stacks<br/>key, EKS"] --> U2["build image,<br/>push to ECR"] --> U3["helm upgrade<br/>on EKS"]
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
| After the MVP: investigation agent, observability, portal `infra/` (EKS) and risk analytics portal | Planned |

Step-by-step infrastructure progress: [deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md#progress).
