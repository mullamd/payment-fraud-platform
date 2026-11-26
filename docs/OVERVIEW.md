# Project Overview

A real-time payment fraud detection platform on AWS, shown in diagrams. Card payments stream through Kafka, are scored by rules and a machine-learning model, and suspicious payments are investigated by an AI agent whose report an analyst reviews. Details are in [ARCHITECTURE.md](ARCHITECTURE.md); every document is listed in the [docs index](README.md).

AWS foundation (pipeline, permissions, network): [infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md).

> All data is synthetic. No real customer, card or account data is used anywhere in this project.

| | |
|---|---|
| Purpose | Portfolio project: event-driven fraud detection, AI investigation, banking-style delivery |
| AWS region | `us-east-1` |
| Environments | dev, preprod, prod, created and deleted on demand |
| Built so far | AWS foundation: GitLab OIDC access, pipeline, network in dev |
| Next | VPC endpoints, then the `platform` product (KMS, IAM roles, security groups) |

---

## 1. The whole project at a glance

Three repositories, three pipelines, one AWS account. Each repository deploys only what it owns.

```mermaid
flowchart LR
  subgraph gitlab["GitLab"]
    INFRA["cloudformation-infra<br/>all AWS resources<br/>and permissions"]
    BACK["payment-fraud-platform<br/>simulator, scoring,<br/>investigation agent, ML"]
    PORTAL["risk-analytics-portal<br/>Streamlit portal,<br/>Dockerfile, Helm chart"]
  end
  subgraph aws["AWS us-east-1"]
    CFN["CloudFormation stacks<br/>network, platform, data,<br/>streaming, containers<br/>+ SSM outputs"]
    LAMBDA["ECR image, then<br/>Lambda: scoring + agent"]
    EKS["ECR image, then<br/>EKS: portal pod"]
  end
  INFRA -- "change sets" --> CFN
  BACK -- "push image,<br/>update function" --> LAMBDA
  PORTAL -- "push image,<br/>helm upgrade" --> EKS

  classDef built fill:#d5ecea,stroke:#0d7a73,color:#16232a
  classDef planned fill:#ffffff,stroke:#8a9aa1,stroke-dasharray:5 4,color:#4a5d66
  class INFRA,CFN built
  class BACK,PORTAL,LAMBDA,EKS planned
```

Green: built. Dashed: designed, not built yet. The infrastructure stacks publish names and IDs to SSM Parameter Store; the other two pipelines read them instead of hard-coding anything.

| Repository | Contains | Never contains |
|---|---|---|
| `cloudformation-infra` | CloudFormation for every AWS resource and permission | Application code |
| `payment-fraud-platform` (this one) | Backend code, tests, Dockerfiles | CloudFormation, UI code, Helm |
| `risk-analytics-portal` | Streamlit portal, Dockerfile, Helm chart | CloudFormation, backend code |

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
    I1["validate templates"] --> I2["change set, plan,<br/>safety check"] --> I3["deploy dev, then<br/>preprod and prod<br/>with approval"]
  end
  subgraph back["payment-fraud-platform pipeline"]
    B1["lint, unit tests,<br/>security scans"] --> B2["build image,<br/>push to ECR"] --> B3["update Lambda,<br/>move live alias"]
  end
  subgraph ui["risk-analytics-portal pipeline"]
    U1["lint, tests,<br/>Helm lint"] --> U2["build image,<br/>push to ECR"] --> U3["helm upgrade<br/>on EKS"]
  end
  I3 -. "SSM: names and IDs" .-> B2
  I3 -. "SSM: cluster name" .-> U3
```

All three log in to AWS with GitLab OIDC: no stored AWS keys. Images are tagged with the commit SHA and promoted unchanged from dev to prod. See [WORKFLOW.md](WORKFLOW.md).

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
| Interface VPC endpoints | Next |
| Platform product: KMS, IAM roles, security groups | Planned |
| Containers (ECR, EKS), streaming (MSK), data (DynamoDB, S3, Athena) | Planned |
| Backend: simulator, scoring Lambda, investigation agent | Planned |
| Risk analytics portal | Planned |

Step-by-step infrastructure progress: [deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md#progress).
