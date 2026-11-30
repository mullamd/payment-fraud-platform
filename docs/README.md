# Documents

Every document for the payment fraud platform, across all three repositories.

## Start here

| Document | What it covers |
|---|---|
| [Project overview](OVERVIEW.md) | Diagrams: the whole project, what happens to one payment, how a payment is scored, how each repository delivers, environments, progress |
| [Infrastructure overview](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/OVERVIEW.md) | Diagrams: the infrastructure pipeline, permissions, the dev network |

## Design (this repository)

| Document | What it covers |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, data flow, Kafka design, fraud scoring, Fraud Investigation Agent, network, security, three repositories and who owns what, this repository's `infra/` stacks, the SSM contract |
| [DATA-CONTRACT.md](DATA-CONTRACT.md) | Fields the backend writes and the portal and agent read: payments, decisions, profiles, investigations |
| [WORKFLOW.md](WORKFLOW.md) | Branching, the three pipelines, EventBridge security gate, Lambda deployment, promotion |
| [ENVIRONMENTS.md](ENVIRONMENTS.md) | dev, preprod, prod: stacks, parameters, settings, naming, tagging, account strategy |
| [NOTIFICATIONS.md](NOTIFICATIONS.md) | SNS notifications, post-deployment verification, rollback |
| [COST.md](COST.md) | Cost estimates, cost controls, teardown |
| [BUILD-GUIDE.md](BUILD-GUIDE.md) | Build order for the whole project: what, how and why for every step |

## Platform repository (`cloudformation-infra`)

Guardrails and the shared foundation: bootstrap (pipeline roles, permissions boundary), shared CI templates, network.

| Document | What it covers |
|---|---|
| [Deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md) | Every infrastructure step in detail, with other options, common problems and interview answers; the [ownership model](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md#ownership-model-platform-team-and-app-teams) |
| [Docs index](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/README.md) | Templates, parameter files, pipeline and catalog files in that repository |

## Portal (`risk-analytics-portal`)

| Document | What it covers |
|---|---|
| [README](https://gitlab.com/cloud-engineering-lab1/risk-analytics-portal) | Portal purpose and layout |

## Keeping documents current

| Change | Update |
|---|---|
| New component or data flow | [ARCHITECTURE.md](ARCHITECTURE.md), diagrams in [OVERVIEW.md](OVERVIEW.md) |
| Field added or renamed | [DATA-CONTRACT.md](DATA-CONTRACT.md) first, then the backend and the portal |
| Pipeline or promotion change | [WORKFLOW.md](WORKFLOW.md), diagram 4 in [OVERVIEW.md](OVERVIEW.md) |
| Environment settings | [ENVIRONMENTS.md](ENVIRONMENTS.md), [COST.md](COST.md) |
| Milestone reached | Progress table in [OVERVIEW.md](OVERVIEW.md) |
