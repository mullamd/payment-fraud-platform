# Cost Plan

Target: about **$25–35 per month** for a two-month build, then **$0** after teardown.

Prices are approximate us-east-1 on-demand rates and change over time. Confirm with the [AWS Pricing Calculator](https://calculator.aws/).

## 1. What costs money

### While the platform is running (MSK and EKS on)

| Resource | Size | Approx. |
|---|---|---|
| Amazon MSK | 2 × `kafka.t3.small` | $0.09 / hour |
| Amazon EKS control plane | 1 cluster | $0.10 / hour |
| EKS worker node (private subnet) | 1 × `t3.medium` | $0.04 / hour |
| Interface VPC endpoints for EKS and the MSK trigger | ~10, one Availability Zone in dev | $0.10 / hour |
| **Total** | | **≈ $0.33 / hour** |

Interface endpoints are created with the session and deleted with it; they replace a NAT gateway so private subnets never reach the internet.

### Always on (foundation)

| Resource | Approx. |
|---|---|
| KMS key (one per environment) | $1 / month |
| S3, DynamoDB on-demand, ECR storage | ~$1 / month |
| CloudWatch logs and alarms | $0–2 / month |
| VPC, subnets, S3 and DynamoDB gateway endpoints (no NAT gateway) | $0 |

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
| One 1–2 hour AWS session (including ~30 min MSK/EKS start-up) | $0.60–0.90 |
| Month of daily 1–2 hour sessions | $30–40 |
| Two-month project total | $60–80 |
| After teardown | $0 |

Worst cases the controls below are designed to prevent:

| Mistake | Approx. |
|---|---|
| dev session left running 24/7 for a month | ~$240 |
| All three environments 24/7 at production sizes | ~$1,300 / month |

## 3. Cost controls

| Control | How |
|---|---|
| On-demand platform | MSK and EKS cannot be paused, so they are **deleted and recreated** by the teams that own them: the fraud team's `fraud-streaming` stack (MSK) and the portal team's EKS stack are created with their deploy jobs and removed with their destroy jobs. Data in DynamoDB, S3 and ECR lives in other stacks and is kept |
| Nightly safety net (planned) | A scheduled pipeline in each application repository runs its on-demand destroy jobs (MSK, EKS) every night at 11 PM |
| Budget alerts | AWS Budget at $25 with email alerts |
| No NAT gateway | Private subnets have no internet route. S3 and DynamoDB use free gateway endpoints; other AWS services use interface endpoints only while a session runs. The Investigation Agent runs outside the VPC and calls Bedrock, Athena, DynamoDB and SNS directly, so it needs no endpoints |
| No load balancer | Streamlit reached with `kubectl port-forward` |
| ECR lifecycle policy | Old feature-branch images expire automatically |
| Local-first development | Kafka, DynamoDB Local, Lambdas, and Streamlit run in Docker for free |
| Local GitLab Runner | Avoids the 400 free shared-runner minutes per month |

## 4. Teardown

Run at the end of the project. Every stack is deleted through its pipeline destroy job, so the teardown is recorded like every deployment:

1. Portal repository: `helm uninstall risk-analytics-portal`, then its destroy jobs (EKS, then its base stack)
2. This repository: destroy jobs in reverse order of creation: `fraud-observability`, `fraud-data`, `fraud-streaming`, `fraud-base`
3. `cloudformation-infra`: the `network` destroy job, last of the stacks because every other stack uses it. dev and prod need `CONFIRM_DESTROY=<stack name>`; prod's destroy job turns off termination protection after the confirmation passes
4. Empty and delete retained S3 buckets and DynamoDB tables (`DeletionPolicy: Retain`)
5. Delete ECR images and repositories
6. Schedule KMS key deletion for both keys (AWS waits 7–30 days)
7. Delete CloudWatch log groups
8. Delete the bootstrap stack `pfp-bootstrap-gitlab-oidc` by hand (it holds every pipeline's roles, so it goes last)
9. Remove the AWS Budget
10. Check the Billing console a few days later to confirm $0

Before teardown, save architecture diagrams, screenshots, measured metrics, and the demo video. The code stays in GitLab.
