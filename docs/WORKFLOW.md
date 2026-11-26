# Delivery Workflow

How a change moves from a developer's laptop to production.

## 0. Three repositories, three pipelines

| | A. Infrastructure: `cloudformation-infra` | B. Backend: `payment-fraud-platform` (this repository) | C. Portal: `risk-analytics-portal` |
|---|---|---|---|
| Changes | CloudFormation templates and parameters | Backend code (simulator, scoring, investigation agent, ML), Dockerfiles | Streamlit portal, Dockerfile, Helm chart |
| Pipeline | Validate → merge request → approved deploy → CloudFormation creates or updates resources | Test → build → push images to ECR → update Lambda functions | Test → build → push image to ECR → `helm upgrade` on EKS |
| AWS permissions | Create and update infrastructure and IAM | Push its images, update its Lambda code and aliases. Cannot create infrastructure | Push its image, deploy to its EKS namespace. Cannot create infrastructure |

**A. Infrastructure deployment**

1. Developer changes a product, for example `products/network/template.yaml`.
2. Pushes a feature branch to GitLab.
3. GitLab CI validates the template (yamllint, cfn-lint, parameter files, secret detection; cfn-guard planned).
4. A merge request is reviewed and merged.
5. The pipeline authenticates to AWS with OIDC, creates a change set, prints the plan and stops if anything would be replaced or removed.
6. AWS CloudFormation updates dev automatically; preprod and prod wait for a maintainer's approval. Environments are deleted with manual destroy jobs.

**B. Backend deployment** (the rest of this document)

1. Developer changes backend or data pipeline code.
2. GitLab CI tests and builds the code.
3. CI pushes the container images to Amazon ECR.
4. A deployment job updates the Lambda functions.
5. The backend uses the infrastructure and permissions configured by `cloudformation-infra`.

**C. Portal deployment** follows the same steps in `risk-analytics-portal`, with `helm upgrade` on EKS as the deployment job.

The pipelines are independent. A template change does not rebuild an application image, and pushing an image to ECR does not update an application by itself: only the deployment job does. When a change needs new infrastructure, the `cloudformation-infra` merge request is merged first. When a change alters the shape of the data, [DATA-CONTRACT.md](DATA-CONTRACT.md) is updated first and the backend and portal change in step.

## 1. Branching strategy

| Branch | Purpose | Rules |
|---|---|---|
| `main` | Source of truth; always deployable | Protected: no direct pushes, no force push, merge only via merge request (Maintainers) |
| `feature/*` | One branch per task, e.g. `feature/PFP-101-velocity-rule` | Branched from `main`, short-lived, deleted after merge |
| `hotfix/*` | Urgent production fix | Branched from `main`, goes through the same pipeline |
| Tags `v*` | Release versions, e.g. `v1.2.0` | Only tags deploy to prod |

**Merge request rules:** all threads resolved, source branch deleted on merge, squash commits encouraged, pipeline must succeed (enabled once the pipeline exists).

**Commit messages** follow Conventional Commits: `feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`, `ci:`.

Both repositories use the same branching rules.

## 2. Developer workflow (application)

1. `git switch -c feature/PFP-123-short-description`
2. Commit and push. The pipeline runs lint, unit tests, and security scans.
3. Optionally run the manual `deploy:dev` job to try the change in dev.
4. Open a merge request to `main`.
5. Review, resolve all threads, merge.
6. `main` builds once and deploys automatically to dev.
7. Preprod and prod are deployed by approval; prod only from a release tag.

## 3. Backend pipeline

```mermaid
flowchart TD
    A[Push to feature branch] --> B[Merge request]
    B --> C[Merge to main]
    C --> D[Validate<br/>lint · tests · SAST · secrets · deps]
    D --> E[Build 2 images<br/>push to ECR as sha tag]
    E --> F[Amazon Inspector scan]
    F --> G{EventBridge gate<br/>critical CVEs?}
    G -- yes --> H[Block deploy<br/>SNS alert]
    G -- no --> I[API destination<br/>triggers GitLab deploy pipeline]
    I --> J[Update Lambda code<br/>publish version · move live alias]
    J --> L[Post-deploy verification]
    L --> M[dev → preprod → prod]
```

### Stages

| Stage | Jobs |
|---|---|
| `validate` | yamllint, ruff, pytest, GitLab SAST, secret detection, dependency scanning |
| `build` | `docker build` for `fraud-scoring` and `fraud-investigation-agent`; container scanning; push to ECR with tag `sha-<commit>` |
| `deploy` | Read function names from SSM; `aws lambda update-function-code` + publish version + update `live` alias |
| `verify` | Health checks, end-to-end business tests, bake period (see [NOTIFICATIONS.md](NOTIFICATIONS.md)) |
| `notify` | SNS email with result |
| manual | `lambda-rollback` |

Infrastructure jobs (cfn-lint, change sets, creating and removing MSK and EKS, destroy jobs, drift detection) run in the `cloudformation-infra` pipeline. The portal image build and Helm deployment run in the `risk-analytics-portal` pipeline.

## 4. Security gate (EventBridge)

1. A new image is pushed to ECR.
2. Amazon Inspector scans it and emits a scan-complete event.
3. An EventBridge rule evaluates the finding counts.
4. **Critical findings:** deployment is blocked and SNS emails the team the image tag and CVE list.
5. **No critical findings:** an EventBridge **API destination** calls the GitLab pipeline trigger API with `IMAGE_TAG`. The GitLab token is stored in an EventBridge **connection** (Secrets Manager).

Result: nothing reaches EKS or Lambda without passing a vulnerability scan.

## 5. Build once, deploy many

Images are built once on `main` and the **same image tag** is promoted through every environment. Nothing is rebuilt between dev and prod, so what was tested is exactly what is released. Feature-branch images never reach preprod or prod.

## 6. Environment promotion

| Environment | Trigger | Verification |
|---|---|---|
| dev | Automatic on merge to `main` | Health checks + smoke test |
| preprod | Manual approval, after dev | Integration tests, load test, security checks, 10-minute bake |
| prod | Release tag `v*` + manual approval | Smoke test, 10-minute bake, monitoring |

Details per environment are in [ENVIRONMENTS.md](ENVIRONMENTS.md).

## 7. Lambda deployment

```bash
FUNCTION=$(aws ssm get-parameter --name /pfp/$ENV/data/lambda/fraud-scoring --query Parameter.Value --output text)
aws lambda update-function-code --function-name "$FUNCTION" --image-uri "$ECR_REPO:$IMAGE_TAG"
aws lambda wait function-updated --function-name "$FUNCTION"
VERSION=$(aws lambda publish-version --function-name "$FUNCTION" --query Version --output text)
aws lambda update-alias --function-name "$FUNCTION" --name live --function-version "$VERSION"
```

- Event sources (MSK, DynamoDB Streams) invoke the `live` alias, so traffic moves only when the alias moves.
- Rollback points the alias back to the previous version, which takes seconds.
- The same steps deploy `fraud-investigation-agent`.

The portal is deployed with Helm from the `risk-analytics-portal` repository (`helm upgrade --install ... --atomic --wait`).

## 8. GitLab settings

- Protected branch `main` (merge: Maintainers, push: No one, force push off).
- Protected tags `v*`.
- Approval for `preprod` and `prod`: manual jobs on the protected `main` branch, which only maintainers can run (GitLab Free). Protected environments with required approvers are the GitLab Premium equivalent.
- Pipeline variables allowed for Maintainers only (needed for `CONFIRM_DESTROY` and `ALLOW_DESTRUCTIVE_CHANGES`).
- Separate OIDC IAM role per environment **and per repository**: each application role can push only its own images and update only its own services, none can create infrastructure, and a dev role cannot change prod. The roles are defined in `cloudformation-infra` (`platform` product).
- CI/CD runs on a GitLab Runner on the developer machine (Docker executor) to avoid shared-runner minute limits.
