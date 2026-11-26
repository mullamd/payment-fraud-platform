# Real-Time Payment Fraud Detection Platform

**[Project overview (diagrams)](docs/OVERVIEW.md)** · **[All documents](docs/README.md)** · [Infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md)

Event-driven fraud detection for card payments on AWS: Amazon MSK (Kafka) streams transactions to a Lambda scoring service (rules + XGBoost), decisions land in DynamoDB and S3/Athena, suspicious payments are investigated by an AI agent (Amazon Bedrock) whose report an analyst reviews, and analysts work in a Streamlit portal on Amazon EKS.

Infrastructure is defined in AWS CloudFormation and delivered through GitLab CI/CD (feature branches → `main` → dev → preprod → prod, with manual approval for preprod and prod) with security scanning, a vulnerability gate, Helm deployments, and post-deployment verification. Environments are created on demand and deleted when idle.

> 🚧 Work in progress. Architecture and design documents are in [`docs/`](docs/).

All data in this project is synthetic. No real customer or card data is used.
