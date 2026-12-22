# Delivery Workflow

How a change moves from a developer's laptop to production.

> **Built or planned?** Built: branches and merge requests, checks and tests, the three pipelines with OIDC, change sets with a safety check, approvals, images in ECR with a scan on push, and the demo jobs (section 9). **Planned:** the EventBridge security gate with Amazon Inspector (section 4), Lambda versions with a `live` alias (section 7), automatic verification after a deploy, and notification emails.

## 0. Three repositories, three pipelines

Each team owns its own infrastructure and deploys it with its own pipeline. All three pipelines include the same shared CI templates from `cloudformation-infra/ci/` (pinned to a version such as `ci-v2`), so every repository plans, checks, approves and destroys CloudFormation stacks the same way.

| | A. Platform: `cloudformation-infra` | B. Backend: `payment-fraud-platform` (this repository) | C. Portal: `risk-analytics-portal` |
|---|---|---|---|
| Owns | Bootstrap (pipeline roles, permissions boundary), CI templates, network | `infra/`: KMS key, MSK, DynamoDB, S3, Athena, Lambdas, ECR, roles; backend code | `infra/`: KMS key, EKS, ECR, pod role; portal code and Helm chart |
| Pipeline | Validate → deploy shared stacks (network) → approvals | Validate → test → build → push the image to ECR → deploy (its own stacks and Lambda functions) | Validate → **infra** (its own stacks, EKS) → build → push image to ECR → `helm upgrade` → verify |
| AWS permissions | Shared stacks only; the bootstrap is applied by an administrator | Its own `pfp-*-fraud-*` stacks; may create roles only with the permissions boundary; push its images; update its Lambda functions | Its own `pfp-*-portal-*` stacks; roles only with the boundary; push its image; deploy to its EKS namespace |

**A. Platform deployment**

1. A change to the bootstrap, the CI templates or the network goes through a merge request in `cloudformation-infra`.
2. The pipeline creates a change set, prints the plan and stops if anything would be replaced or removed, unless a maintainer approves.
3. dev updates automatically; preprod and prod wait for approval. The bootstrap itself is applied by an administrator with a reviewed change set.
4. A new version of the CI templates is tagged (`ci-v2`); application teams upgrade when ready.

**B. Backend deployment** (the rest of this document)

1. A developer changes backend code, its infrastructure in `infra/`, or both, in one merge request.
2. GitLab CI validates templates and code (cfn-lint, ruff, pytest, scans).
3. CI builds the image and pushes it to Amazon ECR.
4. The `deploy` stage deploys this repository's stacks from `infra/` with the shared templates (same plan, safety check and approvals as the platform).
5. Manual deploy jobs put the newest image on the Lambda functions.

**C. Portal deployment** follows the same steps in `risk-analytics-portal`, with its EKS stack in `infra` and `helm upgrade` as the deployment job.

The pipelines are independent: a change in one repository never rebuilds another. Names and IDs are shared through SSM Parameter Store. When a change alters the shape of the data, [DATA-CONTRACT.md](DATA-CONTRACT.md) is updated first and the backend and portal change in step. A change to the shared network or guardrails is merged in `cloudformation-infra` first.

## 1. Branching strategy

| Branch | Purpose | Rules |
|---|---|---|
| `main` | Source of truth; always deployable | Protected: no direct pushes, no force push, merge only via merge request (Maintainers) |
| `feature/*` | One branch per task, e.g. `feature/PFP-101-velocity-rule` | Branched from `main`, short-lived, deleted after merge |
| `hotfix/*` | Urgent production fix | Branched from `main`, goes through the same pipeline |
| Tags `v*` | Release versions, e.g. `v1.2.0` | Mark a release (planned); prod deploys from `main` after approval |

**Merge request rules:** all threads resolved, source branch deleted on merge, squash commits encouraged, pipeline must succeed (enabled once the pipeline exists).

**Commit messages** follow Conventional Commits: `feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`, `ci:`.

All three repositories use the same branching rules.

## 2. Developer workflow (application)

1. `git switch -c feature/PFP-123-short-description`
2. Commit and push. The pipeline runs lint, unit tests, and security scans.
3. Open a merge request to `main`.
4. Review, resolve all threads, merge.
5. `main` builds the image once and deploys the always-on stacks to dev; on-demand stacks and Lambda updates are manual jobs.
6. Preprod and prod are deployed from `main` by approval.

## 3. Backend pipeline

Dashed boxes are planned, not built.

```mermaid
flowchart TD
    A[Push to feature branch] --> B[Merge request]
    B --> C[Merge to main]
    C --> D[Validate<br/>cfn-lint · lint · tests · SAST · secrets]
    D --> E[Build 1 image<br/>push to ECR as sha tag<br/>basic scan on push]
    E --> IN[Deploy to dev<br/>own stacks via shared ci-v2 templates<br/>change set · safety check]
    IN --> LU[Update Lambdas<br/>manual job]
    LU --> M[preprod → prod<br/>manual approval]
    E -.-> F[Amazon Inspector scan]
    F -.-> G{EventBridge gate<br/>critical CVEs?}
    G -. yes .-> H[Block deploy<br/>SNS alert]
    G -. no .-> I[API destination<br/>triggers GitLab deploy pipeline]
    I -.-> J[Publish version<br/>move live alias]
    J -.-> L[Post-deploy verification]

    classDef planned stroke-dasharray: 5 5
    class F,G,H,I,J,L planned
```

### Stages

| Stage | Jobs |
|---|---|
| `validate` | yamllint, ruff, cfn-lint on `infra/`, parameter files |
| `test` | pytest with coverage, GitLab SAST, secret detection |
| `build` | `docker build` for the one image `fraud-scoring` (scoring, simulator and investigation agent); smoke test in the pipeline; push to ECR tagged with the full commit SHA; ECR scans on push |
| `deploy` | This repository's stacks with the shared CI templates: change set, safety check, approvals for preprod and prod. The jobs for `fraud-processing` and `fraud-agent` put the newest image on the Lambdas |
| `demo` | Manual: send payments, run the investigation agent |
| `verify` (planned) | Health checks, end-to-end business tests, bake period (see [NOTIFICATIONS.md](NOTIFICATIONS.md)) |
| `notify` (planned) | SNS email with result |
| `destroy` | Manual destroy jobs |

### How the scoring image is built

One image, three Lambda functions: the **scoring** Lambda uses the image's default command (`handler.handler`); the **simulator** Lambda uses the command `simulator_handler.handler`, and the **investigation agent** uses `agent_handler.handler`. One build, one scan and one version to track for all three.

```mermaid
flowchart LR
  MR["Merge request<br/>changes src/ or services/"] --> B1["build:scoring-image<br/>docker build + smoke test<br/>(no AWS access)"]
  MAIN["Merge to main"] --> B2["build:scoring-image:dev<br/>OIDC sign-in"]
  B2 --> CHK{"image for this<br/>commit in ECR?"}
  CHK -- yes --> SKIP["skip"]
  CHK -- no --> BLD["docker build<br/>+ smoke test"] --> PUSH["push to ECR<br/>pfp-dev-fraud-scoring:&lt;commit SHA&gt;<br/>scanned on push"]

  classDef fraudc fill:#eeedfe,stroke:#534ab7,color:#26215c
  class B1,B2,BLD,PUSH fraudc
```

| Detail | Choice |
|---|---|
| Base image | `public.ecr.aws/lambda/python:3.12`, AWS's official Lambda image (runtime and `boto3` included) |
| Contents | `pydantic`, `kafka-python` (the simulator's sender), `src/pfp/`, the entry points `handler.py`, `simulator_handler.py` and `agent_handler.py` only; `.dockerignore` is an allow-list, so tests, docs and secrets can never enter the image |
| Smoke test | The base image's runtime emulator answers Lambda calls inside the container; the job sends `services/scoring/sample-event.json` (3 payments, 1 broken record) and requires 3 decisions and 1 rejection. A unit test runs the same file, so the numbers can't drift. Then the same image is started with the simulator command in dry-run mode (`{"count": 3, "rate": 100, "dry_run": true}`) and must report 3 payments sent, without Kafka |
| Tag | Full commit SHA. The repository has immutable tags, so an image always maps to one commit; a rerun for the same commit skips |
| Repository | Read from SSM `/pfp/dev/fraud-base/ecr/fraud-scoring`, not hard-coded |
| Permissions | The fraud deploy role may push and pull only `pfp-<env>-fraud-*` repositories; it cannot delete images or repositories, or push to another team's repository (checked with the policy simulator) |
| Architecture | x86_64 (simplest on GitLab's runners); arm64 is a later cost option |
| OS updates | `dnf upgrade -y --releasever=latest` at build time: the base image lags behind OS security fixes. The first image (no updates) scanned 0 critical, 24 high, 23 medium, 7 low, all in OS packages; none in our code |
| Scanning | ECR basic scanning (free) checks OS packages only, not Python libraries; Amazon Inspector enhanced scanning covers both (planned with the security gate) |

This repository's own infrastructure jobs (including creating and removing MSK on demand) run in the `deploy` and `destroy` stages above. Shared infrastructure (network) and the bootstrap belong to `cloudformation-infra`. The portal's EKS cluster, image build and Helm deployment run in the `risk-analytics-portal` pipeline.

## 4. Security gate (EventBridge, planned)

1. A new image is pushed to ECR.
2. Amazon Inspector scans it and emits a scan-complete event.
3. An EventBridge rule evaluates the finding counts.
4. **Critical findings:** deployment is blocked and SNS emails the team the image tag and CVE list.
5. **No critical findings:** an EventBridge **API destination** calls the GitLab pipeline trigger API with `IMAGE_TAG`. The GitLab token is stored in an EventBridge **connection** (Secrets Manager).

Result: nothing would reach EKS or Lambda without passing a vulnerability scan.

## 5. Build once, deploy many

Images are built once on `main` and the **same image tag** is promoted through every environment. Nothing is rebuilt between dev and prod, so what was tested is exactly what is released. Feature-branch images never reach preprod or prod.

## 6. Environment promotion

| Environment | Trigger | Verification (planned) |
|---|---|---|
| dev | Automatic on merge to `main` | Health checks + smoke test |
| preprod | Manual approval, after dev | Integration tests, load test, security checks, 10-minute bake |
| prod | Manual approval, after preprod | Smoke test, 10-minute bake, monitoring |

Details per environment are in [ENVIRONMENTS.md](ENVIRONMENTS.md).

## 7. Lambda deployment (versions and alias planned)

Today the manual deploy job passes the newest image to CloudFormation, which updates the function. The design for a running production system:

```bash
FUNCTION="pfp-$ENV-fraud-scoring"
aws lambda update-function-code --function-name "$FUNCTION" --image-uri "$ECR_REPO:$IMAGE_TAG"
aws lambda wait function-updated --function-name "$FUNCTION"
VERSION=$(aws lambda publish-version --function-name "$FUNCTION" --query Version --output text)
aws lambda update-alias --function-name "$FUNCTION" --name live --function-version "$VERSION"
```

- Event sources invoke the `live` alias, so traffic moves only when the alias moves.
- Rollback points the alias back to the previous version, which takes seconds.
- The same steps would deploy the investigation agent.

The portal is deployed with Helm from the `risk-analytics-portal` repository (`helm upgrade --install ... --atomic --wait`).

## 8. GitLab settings

- Protected branch `main` (merge: Maintainers, push: No one, force push off).
- Protected tags `v*`.
- Approval for `preprod` and `prod`: manual jobs on the protected `main` branch, which only maintainers can run (GitLab Free). Protected environments with required approvers are the GitLab Premium equivalent.
- Pipeline variables allowed for Maintainers only (needed for `CONFIRM_DESTROY` and `ALLOW_DESTRUCTIVE_CHANGES`).
- Separate OIDC deploy and execution roles **per repository**, defined in the `cloudformation-infra` bootstrap: each may change only its own stacks (`pfp-*-fraud-*` here), may create IAM roles only if they carry the permissions boundary, and cannot change its own permissions. Splitting them further per environment (a dev role that cannot touch prod) is the production next step.
- CI/CD runs on a GitLab Runner on the developer machine (Docker executor) to avoid shared-runner minute limits.

## 9. Live demo: sending payments and watching decisions

Two programs, both in this repository:

| Program | Runs where | What it does |
|---|---|---|
| `src/pfp/producer.py` (sender) | Inside the VPC: the simulator Lambda, because MSK has no public access | Sends simulated payments to `payments.raw` at a fixed rate; key = `card_id`; IAM sign-in on port 9098 |
| `src/scripts/live_feed.py` | Your computer | Follows the scoring Lambda's CloudWatch logs and prints each decision with its reasons, plus running totals |

```text
python -m pfp.producer --count 1000 --rate 15 --dry-run     # preview on a laptop: prints, sends nothing
python src/scripts/live_feed.py                             # watch decisions live (Ctrl+C to stop)
```

```text
14:32:07  APPROVE  0.00  card-r1211143000-1017      $64.12  US  grocery       -
14:32:07  BLOCK    0.95  card-r1211143000-1042   $1,840.22  US  crypto        amount_spike, new_device, high_risk_merchant
--- 214 scored: 198 approved, 9 review, 7 blocked, 0 rejected | latency p50 84 ms, max 310 ms ---
```

**How a live run works.** The rules need realistic gaps between a card's payments (five payments in ten minutes is suspicious), so the simulator builds days of card activity (each card pays every few hours) and the sender replays it in about a minute, shifted so the last payment is now. 1,000 payments at 15 per second take about 67 seconds and replay about 2.7 days of activity. Each run gets its own run ID (for example `r1211143000`) in every card and payment ID, so it never mixes with the profiles and decisions of earlier runs.

**Rehearsal without AWS** (the same 1,000 payments, scored locally): 922 approved, 43 review, 35 blocked; all 78 injected fraud payments flagged and no normal payment flagged. That shows the rules match the simulator's patterns, not real-world accuracy.

### Running a demo session (dev, about $1 per hour)

All buttons are manual jobs on the latest `main` pipeline (Build → Pipelines). Nothing runs, and nothing costs, until you click.

| Step | Job | Takes | What happens |
|---|---|---|---|
| 1 | ▶ `deploy:fraud-streaming:dev` | 5-10 min | Kafka cluster (about $0.75 per hour from now) |
| 2 | ▶ `deploy:fraud-processing:dev` | 3-5 min | Looks up the newest image and the brokers (printed in the log), creates both Lambdas, the Kafka trigger and the dashboard, then creates the topic `payments.raw` |
| 3 | `python src/scripts/live_feed.py` on your computer, and the dashboard `pfp-dev-fraud-live` | | Watch decisions arrive |
| 4 | ▶ `send-payments:dev` | about 2 min | Sends 1,000 payments at 15 per second (change with `PAYMENT_COUNT`, `PAYMENT_RATE`), waits for the scoring Lambda and prints this run's APPROVE / REVIEW / BLOCK counts. Repeat as often as you like |
| 5 | ■ `destroy:fraud-processing:dev` | 10-20 min | Removes the Lambdas, trigger and dashboard. Slow because AWS removes the Lambdas' network interfaces in the background (no cost while it waits) |
| 6 | ■ `destroy:fraud-streaming:dev` | 5-10 min | Removes Kafka: costs stop |

**First live run (2026-12-11):** 1,000 payments in 66.6 seconds; 922 approved, 43 review, 35 blocked, exactly as in the rehearsal above; 1,000 decisions in DynamoDB, the same counts from Athena; the whole session took about 50 minutes and cost about $1.

Decisions stay in DynamoDB and S3 (`fraud-data`, always on, about $0 idle), so they can be queried with Athena after the session.

### Running the investigation agent (dev, about 1 cent per payment)

Works at any time: it needs neither Kafka nor EKS, only saved decisions.

| Step | Job | What happens |
|---|---|---|
| 1 | ▶ `deploy:fraud-agent:dev` | Once, and again after the agent's code changes: puts the newest image on the Lambda |
| 2 | ▶ `investigate:dev` | Investigates the 3 riskiest waiting payments (change with `CASE_LIMIT`, or choose one with `PAYMENT_ID`). The log starts with what was asked and ends with verdicts and token counts |
| 3 | Open the portal | The reports are under **AI investigation reports** |

**Order matters.** Deploy Kafka before processing, and destroy processing before Kafka. A new session always starts with both destroyed: the trigger points at one cluster, and a new cluster would mean replacing it, which the pipeline's safety check stops.

**Safety limits:** at most 100 payments per second (a demo, not a load test); the sender creates `payments.raw` (6 partitions) if it is missing, because MSK Serverless does not create topics automatically. The live feed shows card IDs, amounts, country and category, never the free-text merchant name.
