# Cost Plan

Target: about **$25–35 per month** for a two-month build, then **$0** after teardown.

Prices are approximate us-east-1 on-demand rates and change over time. Confirm with the [AWS Pricing Calculator](https://calculator.aws/).

## 1. What costs money

### While the platform is running (MSK and EKS on)

| Resource | Size | Approx. |
|---|---|---|
| Amazon MSK | 2 × `kafka.t3.small` | $0.09 / hour |
| Amazon EKS control plane | 1 cluster | $0.10 / hour |
| EKS worker node | 1 × `t3.medium` | $0.04 / hour |
| Public IPv4 address | 1 | $0.005 / hour |
| **Total** | | **≈ $0.24 / hour** |

### Always on (foundation)

| Resource | Approx. |
|---|---|
| KMS key (one per environment) | $1 / month |
| S3, DynamoDB on-demand, ECR storage | ~$1 / month |
| CloudWatch logs and alarms | $0–2 / month |
| VPC (no NAT gateway; gateway endpoints are free) | $0 |

### Usage-based

| Resource | Approx. |
|---|---|
| Lambda | Within free tier at this volume |
| Athena | $5 per TB scanned; cents at this data size |
| Bedrock | $1–5 / month with light use; model ID is a parameter |

## 2. Expected spend

| Scenario | Approx. |
|---|---|
| Local development (Docker) | $0 |
| One 1–2 hour AWS session (including ~30 min MSK/EKS start-up) | $0.50–0.75 |
| Month of daily 1–2 hour sessions | $25–35 |
| Two-month project total | $50–70 |
| After `destroy-all` | $0 |

Worst cases the controls below are designed to prevent:

| Mistake | Approx. |
|---|---|
| dev left running 24/7 for a month | ~$180 |
| All four environments 24/7 at production sizes | ~$1,550 / month |

## 3. Cost controls

| Control | How |
|---|---|
| On-demand platform | MSK and EKS cannot be paused, so they are **deleted and recreated**: `platform-up` sets `EnableStreaming=true, EnableEks=true`; `platform-down` sets both to `false`. Data in DynamoDB, S3, and ECR is kept |
| Nightly safety net | Scheduled GitLab pipeline runs `platform-down` every night at 11 PM |
| Budget alerts | AWS Budget at $30 with email at 50%, 80%, 100% |
| No NAT gateway | VPC Lambda uses only free gateway endpoints; Bedrock and SNS are called from the Alert Lambda outside the VPC |
| No load balancer | Streamlit reached with `kubectl port-forward` |
| ECR lifecycle policy | Old feature-branch images expire automatically |
| Local-first development | Kafka, DynamoDB Local, Lambdas, and Streamlit run in Docker for free |
| Local GitLab Runner | Avoids the 400 free shared-runner minutes per month |

## 4. Teardown (`destroy-all`)

Run at the end of the project:

1. `helm uninstall fraud-analytics-ui`
2. Disable termination protection and delete `pfp-dev`, `pfp-sit`, `pfp-preprod`, `pfp-prod`
3. Empty and delete retained S3 buckets and DynamoDB tables (`DeletionPolicy: Retain`)
4. Delete ECR images and repositories
5. Schedule KMS key deletion (AWS waits 7–30 days)
6. Delete CloudWatch log groups
7. Delete the bootstrap stack (GitLab OIDC role, artifact bucket)
8. Remove the AWS Budget
9. Check the Billing console a few days later to confirm $0

Before teardown, save architecture diagrams, screenshots, measured metrics, and the demo video. The code stays in GitLab.
