# Real-Time Payment Fraud Detection Platform

**[Project 1: Payment Fraud Detection, the whole project in diagrams](PROJECT-1-Payment-Fraud-Detection.md)**

**[Project overview (diagrams)](docs/OVERVIEW.md)** · **[All documents](docs/README.md)** · [Infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md)

Real-time fraud detection for card payments on AWS: payments stream through Amazon MSK (Kafka), a Lambda scores each one with fraud rules, an AI agent (Claude on Amazon Bedrock) investigates the risky ones, and analysts see the decisions and the reports in a Streamlit portal on Amazon EKS.

## The project in one picture

```mermaid
flowchart LR
  PAY["Card payment<br/>(made-up data)"] --> K["Kafka<br/>carries payments"]
  K --> SC["Fraud scoring<br/>Lambda, 5 rules"]
  SC --> DEC[("Decisions<br/>DynamoDB, S3")]
  DEC --> POR["Portal<br/>web page on EKS"]
  DEC --> AG["AI agent<br/>explains why<br/>Claude on Bedrock"]
  AG --> POR
  POR --> PER["Analyst<br/>a person decides"]

  classDef mine fill:#d5ecea,stroke:#0d7a73,stroke-width:3px,color:#16232a
  classDef built fill:#ffffff,stroke:#0d7a73,color:#16232a
  classDef person fill:#f1efe8,stroke:#5f5e5a,color:#2c2c2a
  class K,SC,DEC,AG mine
  class POR built
  class PAY,PER person
```

Bold green: this repository. Thin green: the portal team.

### How it works

1. **A payment arrives** in Kafka, a message line that never loses its place.
2. **Five rules score it** in a Lambda: APPROVE, REVIEW or BLOCK, with the reasons.
3. **The decision is saved** in DynamoDB (fast lookups) and S3 (history, SQL with Athena).
4. **An AI agent investigates** REVIEW and BLOCK payments when someone starts it: it looks up the facts with read-only tools and writes a short report with its evidence.
5. **An analyst reads it** in the portal, riskiest payments first. The agent recommends; a person always decides.

### A real report

This $4.49 payment looked harmless. The agent saw that it was the start of a **card-testing attack**: a new device, then six more tiny payments in four minutes.

![AI investigation report for a $4.49 payment: likely fraud, with evidence and suggested next steps](docs/images/ai-report-review.png)

More pictures are in the [portal's README](https://gitlab.com/cloud-engineering-lab1/risk-analytics-portal). All data is synthetic.

**Proven on AWS:** 1,000 payments scored end to end in about a minute, 0 errors: **922 approved, 43 to review, 35 blocked**. The portal then read them from a private EKS cluster with a read-only role, and the agent wrote its first reports for about 1 cent each. Kafka, the scoring Lambda and EKS run only during a demo, so the platform costs about $1 a month when idle.

## How it is delivered

Infrastructure is defined in AWS CloudFormation and delivered through GitLab CI/CD (feature branches → `main` → dev → preprod → prod, with manual approval for preprod and prod) with code and secret scanning, image scans, a safety check before anything is replaced or removed, and Helm deployments. Environments are created on demand and deleted when idle.

## Ownership

The fraud team **owns its infrastructure** in this repository's `infra/` folder: its KMS key, MSK, DynamoDB tables, S3, Glue and Athena, the scoring and simulator Lambdas, the investigation agent, ECR repository, roles and dashboard. The pipeline deploys those stacks and the backend code together.

From [`cloudformation-infra`](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra), the platform repository, it uses the shared network, its own pipeline roles, the permissions boundary and the shared CI templates. The portal ([`risk-analytics-portal`](https://gitlab.com/cloud-engineering-lab1/risk-analytics-portal)) owns its own infrastructure, including EKS, and reads fraud data through a read-only role.

> **Built and proven:** detection, storage, the portal and the AI agent. **Planned, not built:** an XGBoost model beside the rules, alerts by email, and starting the agent automatically. The documents in [`docs/`](docs/) mark planned parts.

All data in this project is synthetic. No real customer or card data is used.
