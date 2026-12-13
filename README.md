# Real-Time Payment Fraud Detection Platform

**[Project overview (diagrams)](docs/OVERVIEW.md)** · **[All documents](docs/README.md)** · [Infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md)

Real-time fraud detection for card payments on AWS: payments stream through Amazon MSK (Kafka), a Lambda scores each one with fraud rules, and analysts see the decisions in a Streamlit portal on Amazon EKS. **Planned next:** an AI agent (Amazon Bedrock) that explains risky payments, then an XGBoost model beside the rules.

## The project in one picture

```mermaid
flowchart LR
  PAY["Card payment<br/>(made-up data)"] --> K["Kafka<br/>carries payments"]
  K --> SC["Fraud scoring<br/>Lambda, 5 rules"]
  SC --> DEC[("Decisions<br/>DynamoDB, S3")]
  DEC --> POR["Portal<br/>web page on EKS"]
  DEC -.-> AG["AI agent<br/>explains why<br/>(planned)"]
  AG -.-> POR
  POR --> PER["Analyst<br/>a person decides"]

  classDef mine fill:#d5ecea,stroke:#0d7a73,stroke-width:3px,color:#16232a
  classDef built fill:#ffffff,stroke:#0d7a73,color:#16232a
  classDef planned fill:#ffffff,stroke:#8a9aa1,stroke-dasharray:5 4,color:#4a5d66
  classDef person fill:#f1efe8,stroke:#5f5e5a,color:#2c2c2a
  class K,SC,DEC mine
  class POR built
  class AG planned
  class PAY,PER person
```

Bold green: this repository. Thin green: the portal team, built. Dashed: planned.

### How it works

1. **A payment arrives** in Kafka, a message line that never loses its place.
2. **Five rules score it** in a Lambda: APPROVE, REVIEW or BLOCK, with the reasons.
3. **The decision is saved** in DynamoDB (fast lookups) and S3 (history, SQL with Athena).
4. **An analyst sees it** in the portal, riskiest payments first. Next, an AI agent will write a short report for each risky payment; a person always decides.

**Proven on AWS:** 1,000 payments scored end to end in about a minute, 0 errors: **922 approved, 43 to review, 35 blocked**. The portal then read them from a private EKS cluster with a read-only role. Kafka, the Lambdas and EKS run only during a demo, so the platform costs about $1 a month when idle.

## How it is delivered

Infrastructure is defined in AWS CloudFormation and delivered through GitLab CI/CD (feature branches → `main` → dev → preprod → prod, with manual approval for preprod and prod) with security scanning, a vulnerability gate, Helm deployments, and post-deployment verification. Environments are created on demand and deleted when idle.

## Ownership

The fraud team **owns its infrastructure** in this repository's `infra/` folder: its KMS key, MSK, DynamoDB tables, S3, Glue and Athena, the scoring and simulator Lambdas, ECR repository, roles and dashboard (later the investigation agent). The pipeline deploys those stacks and the backend code together.

From [`cloudformation-infra`](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra), the platform repository, it uses the shared network, its own pipeline roles, the permissions boundary and the shared CI templates. The portal ([`risk-analytics-portal`](https://gitlab.com/cloud-engineering-lab1/risk-analytics-portal)) owns its own infrastructure, including EKS, and reads fraud data through a read-only role.

> Detection, storage and the portal are built and proven. The AI agent and the XGBoost model are designed, not built yet. Design documents are in [`docs/`](docs/).

All data in this project is synthetic. No real customer or card data is used.
