# Environments

Three environments, each built from the same CloudFormation templates; only the parameter files change. Shared stacks come from [`cloudformation-infra`](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra); each application deploys its own stacks from its own `infra/` folder. Environments are **created when needed and deleted when idle**, both through the pipeline so every change is recorded.

| Environment | Purpose | Users | Deploy | Delete |
|---|---|---|---|---|
| dev | Daily development and experiments | Developers | Automatic on merge to `main` | Manual, typed confirmation |
| preprod | Production-like rehearsal: integration, performance, security, sign-off | QA, business, release manager | Manual approval, only after dev | Manual, one click |
| prod | Live demo system | Fraud analysts | Manual approval, only after preprod | Manual, typed confirmation; AWS termination protection |

A separate SIT environment was used early on and removed: integration testing happens in preprod, which keeps cost and pipeline time down.

## Stacks and parameters

Each infrastructure **product** is its own stack per environment, named `pfp-<env>-<product>`, owned by the team that uses it:

| Owner | Product | dev stack | Contents | Lifetime |
|---|---|---|---|---|
| Platform (`cloudformation-infra`) | network | `pfp-dev-network` | VPC, subnets, route tables, gateway and interface endpoints | Always on |
| Fraud (this repository, `infra/`) | fraud-base | `pfp-dev-fraud-base` | KMS key, ECR repository, IAM roles, security groups | Always on |
| Fraud | fraud-streaming | `pfp-dev-fraud-streaming` | MSK Serverless cluster | On demand |
| Fraud | fraud-processing | `pfp-dev-fraud-processing` | Scoring and simulator Lambdas, Kafka trigger, live dashboard | On demand |
| Fraud | fraud-data | `pfp-dev-fraud-data` | DynamoDB tables, S3 data lake, Glue, Athena | Always on |
| Fraud | fraud-agent | `pfp-dev-fraud-agent` | Investigation agent Lambda and its role | Always on (about $0 idle) |
| Fraud | fraud-observability (planned) | `pfp-dev-fraud-observability` | SNS topics, EventBridge rules, alarms, dashboard | Always on |
| Portal (`risk-analytics-portal`, `infra/`) | portal stacks | `pfp-dev-portal-…` | ECR repository, pod role; EKS cluster and node group (on demand) | Mixed |

The bootstrap stack (`pfp-bootstrap-gitlab-oidc`: pipeline roles and the permissions boundary) is shared by every environment.

Parameter files live next to their templates: `cloudformation-infra/environments/<env>/<product>.json` for shared products and `infra/environments/<env>/<product>.json` in each application repository. They are the only place environment values are kept. Stacks publish their outputs to SSM Parameter Store under `/pfp/<env>/<product>/...`.

| Environment | VPC range |
|---|---|
| dev | `10.10.0.0/16` |
| preprod | `10.30.0.0/16` |
| prod | `10.40.0.0/16` |

## Settings per environment

Alarm notifications, the bake period and preprod load tests are planned.

| Setting | dev | preprod | prod |
|---|---|---|---|
| MSK | Serverless, on demand | Serverless, on demand | Serverless (a busy system would compare provisioned brokers) |
| EKS nodes (private subnets) | 1 | 2 (multi-AZ) | 2–4 (autoscaling) |
| Interface VPC endpoints | 1 Availability Zone | 2 Availability Zones | 2 Availability Zones |
| Lambda concurrency | Low | Production-like | Reserved |
| Log retention | 7 days | 30 days | 365 days |
| Alarm notifications | Developer | Team | On-call |
| Termination protection | Off | Off | On |
| Delete confirmation (`CONFIRM_DESTROY`) | Required | Not required | Required |
| Bake period after deploy | 2 min | 10 min | 10 min |
| Synthetic load | Small | Production-like (load test) | Off |

## Naming and tagging

- Stacks: `pfp-<env>-<product>`; resources: `pfp-<env>-<component>` (for example the `pfp-dev-fraud-decisions` table).
- SSM parameters: `/pfp/<env>/<product>/...`.
- Tags on every resource today:

| Tag | Example |
|---|---|
| `Name` | `pfp-dev-vpc` |
| `Project` | `pfp` |
| `Environment` | `dev` |
| `Owner` | `md-mulla` |
| `ManagedBy` | `CloudFormation` |

Planned additions: `CostCenter` and `DataClassification` (`synthetic`), enforced by a policy-as-code check (cfn-guard) in the validate stage.

## Account strategy

This project runs all environments in **one AWS account**, isolated by naming, separate stacks, separate VPC ranges and IAM roles. In a production bank each environment would live in a **separate AWS account** (AWS Organizations, Control Tower); the templates only need different parameters and a bootstrap per account to support that.

## Running environments cost-effectively

- The dev network stays up (it costs nothing); expensive parts such as MSK, EKS and interface endpoints are created for a session and deleted afterwards.
- preprod and prod are fully defined in code and in the pipeline, created to demonstrate promotion, then deleted with their destroy jobs.
- For demos, preprod and prod can temporarily use dev-sized parameters; the committed parameters still show real production sizing.

See [COST.md](COST.md).
