# Project Overview

A real-time payment fraud detection platform on AWS, shown in diagrams. Card payments stream through Kafka, are scored by rules and a machine-learning model, and suspicious payments are investigated by an AI agent whose report an analyst reviews. Details are in [ARCHITECTURE.md](ARCHITECTURE.md); every document is listed in the [docs index](README.md).

AWS foundation (pipeline, permissions, network): [infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md).

> All data is synthetic. No real customer, card or account data is used anywhere in this project.

| | |
|---|---|
| Purpose | Portfolio project: event-driven fraud detection, AI investigation, banking-style delivery |
| AWS region | `us-east-1` |
| Environments | dev, preprod, prod, created and deleted on demand |
| Built so far | AWS foundation: GitLab OIDC access, safe deploy pipeline, network with endpoints, shared CI templates (`ci-v2`), permissions boundary, this team's own pipeline roles (`pfp-bootstrap-fraud`), and this repository's first stack, `fraud-base` (KMS key, ECR, security groups, scoring role), deployed in dev by the fraud team's own role; `fraud-streaming` (MSK Serverless) proven in dev and deleted again: it runs only while testing |
| Next | Backend code (simulator, fraud rules, scoring Lambda image), then `fraud-data`: the first scored payment (MVP) |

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
  S->>S: rules + XGBoost score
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
  PAY --> ML["XGBoost model"]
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
| Step 16: backend code: simulator, fraud rules, scoring Lambda image | Next |
| Step 17: `fraud-data` (tables, S3, Athena, scoring Lambda): first scored payment (MVP) | Planned |
| After the MVP: investigation agent, observability, portal `infra/` (EKS) and risk analytics portal | Planned |

Step-by-step infrastructure progress: [deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md#progress).
