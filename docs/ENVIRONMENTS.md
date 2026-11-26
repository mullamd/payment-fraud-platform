# Environments

Three environments, built from the same CloudFormation templates in [`cloudformation-infra`](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra). Only the parameter files change. Environments are **created when needed and deleted when idle**, both through the pipeline so every change is recorded.

| Environment | Purpose | Users | Deploy | Delete |
|---|---|---|---|---|
| dev | Daily development and experiments | Developers | Automatic on merge to `main` | Manual, typed confirmation |
| preprod | Production-like rehearsal: integration, performance, security, sign-off | QA, business, release manager | Manual approval, only after dev | Manual, one click |
| prod | Live demo system | Fraud analysts | Manual approval, only after preprod | Manual, typed confirmation; AWS termination protection |

A separate SIT environment was used early on and removed: integration testing happens in preprod, which keeps cost and pipeline time down.

## Stacks and parameters

Each infrastructure **product** is its own stack per environment, named `pfp-<env>-<product>`:

| Product | dev stack | Contents |
|---|---|---|
| network | `pfp-dev-network` | VPC, subnets, route tables, gateway and interface endpoints |
| platform | `pfp-dev-platform` | KMS keys, IAM roles, security groups, Secrets Manager |
| data | `pfp-dev-data` | DynamoDB tables, S3 data lake, Glue, Athena, Lambda functions |
| streaming | `pfp-dev-streaming` | MSK cluster |
| containers | `pfp-dev-containers` | ECR repositories, EKS cluster and node group |
| observability | `pfp-dev-observability` | SNS topics, EventBridge rules, alarms, dashboards |

Parameter files live in `cloudformation-infra/environments/<env>/<product>.json`, the only place environment values are kept. Stacks publish their outputs to SSM Parameter Store under `/pfp/<env>/<product>/...`.

| Environment | VPC range |
|---|---|
| dev | `10.10.0.0/16` |
| preprod | `10.30.0.0/16` |
| prod | `10.40.0.0/16` |

## Settings per environment

| Setting | dev | preprod | prod |
|---|---|---|---|
| MSK brokers | 2 × `kafka.t3.small` | 3 × `kafka.m5.large` | 3 × `kafka.m5.large` |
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

- Stacks: `pfp-<env>-<product>`; resources: `pfp-<env>-<component>` (for example the `pfp-dev-decisions` table).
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
