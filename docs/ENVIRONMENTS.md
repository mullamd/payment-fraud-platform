# Environments

Four environments, each deployed as one CloudFormation root stack from the same templates. Only the parameter file changes.

| Environment | Stack | Purpose | Users |
|---|---|---|---|
| dev | `pfp-dev` | Daily development and experiments | Developers |
| SIT | `pfp-sit` | System integration testing of all components together | QA |
| pre-prod | `pfp-preprod` | Production-like rehearsal: performance, security, UAT sign-off | QA, business, release manager |
| prod | `pfp-prod` | Live system | Fraud analysts |

## Settings per environment

| Setting | dev | SIT | pre-prod | prod |
|---|---|---|---|---|
| MSK brokers | 2 × `kafka.t3.small` | 2 × `kafka.t3.small` | 3 × `kafka.m5.large` | 3 × `kafka.m5.large` |
| EKS nodes | 1 | 1 | 2 (multi-AZ) | 2–4 (autoscaling) |
| Lambda concurrency | Low | Low | Production-like | Reserved |
| Log retention | 7 days | 14 days | 30 days | 365 days |
| Alarm notifications | Developer | Team | Team | On-call |
| Termination protection | Off | Off | On | On |
| Bake period after deploy | 2 min | 2 min | 10 min | 10 min |
| Synthetic load | Small | Medium | Production-like (load test) | Off |
| Deployment | Auto | Auto | Manual approval | Release tag + approval |

Parameter files live in `infra/parameters/{dev,sit,preprod,prod}.json`.

## Naming and tagging

- Stacks: `pfp-{env}`; resources: `pfp-{env}-{component}` (e.g. `pfp-dev-decisions` table).
- SSM parameters: `/pfp/{env}/...`.
- Mandatory tags on every resource (enforced by cfn-guard):

| Tag | Example |
|---|---|
| `Project` | `payment-fraud-platform` |
| `Environment` | `dev` |
| `Owner` | `md-mulla` |
| `CostCenter` | `portfolio` |
| `DataClassification` | `synthetic` |
| `ManagedBy` | `CloudFormation` |

## Account strategy

This project runs all environments in **one AWS account**, isolated by naming, IAM roles, and per-environment OIDC roles. In a production bank each environment would live in a **separate AWS account**; the templates only need different parameters and OIDC roles to support that.

## Running environments cost-effectively

- dev is used day to day and switched on and off with `platform-up` / `platform-down`.
- SIT, pre-prod, and prod are fully defined in code and in the pipeline, but are deployed only to demonstrate promotion, then switched off.
- For demos, pre-prod and prod can temporarily use dev-sized parameters; the committed prod parameters still show real production sizing.

See [COST.md](COST.md).
