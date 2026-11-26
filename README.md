# Real-Time Payment Fraud Detection Platform

**[Project overview (diagrams)](docs/OVERVIEW.md)** · **[All documents](docs/README.md)** · [Infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md)

Event-driven fraud detection for card payments on AWS: Amazon MSK (Kafka) streams transactions to a Lambda scoring service (rules + XGBoost), decisions land in DynamoDB and S3/Athena, blocked payments trigger SNS alerts with Amazon Bedrock case summaries, and analysts explore results in a Streamlit UI on Amazon EKS.

Infrastructure is defined in AWS CloudFormation and delivered through GitLab CI/CD (feature branches → `main` → dev → SIT → pre-prod → prod) with security scanning, a vulnerability gate, Helm deployments, and post-deployment verification.

> 🚧 Work in progress. Architecture and design documents are in [`docs/`](docs/).

All data in this project is synthetic. No real customer or card data is used.
