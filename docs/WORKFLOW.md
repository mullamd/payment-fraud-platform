# Delivery Workflow

How a change moves from a developer's laptop to production.

## 1. Branching strategy

| Branch | Purpose | Rules |
|---|---|---|
| `main` | Source of truth; always deployable | Protected: no direct pushes, no force push, merge only via merge request (Maintainers) |
| `feature/*` | One branch per task, e.g. `feature/PFP-101-velocity-rule` | Branched from `main`, short-lived, deleted after merge |
| `hotfix/*` | Urgent production fix | Branched from `main`, goes through the same pipeline |
| Tags `v*` | Release versions, e.g. `v1.2.0` | Only tags deploy to prod |

**Merge request rules:** all threads resolved, source branch deleted on merge, squash commits encouraged, pipeline must succeed (enabled once the pipeline exists).

**Commit messages** follow Conventional Commits: `feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`, `ci:`.

## 2. Developer workflow

1. `git switch -c feature/PFP-123-short-description`
2. Commit and push. The pipeline runs lint, unit tests, and security scans.
3. Optionally run the manual `deploy:dev` job to try the change in dev.
4. Open a merge request to `main`; the pipeline adds a CloudFormation change set preview.
5. Review, resolve all threads, merge.
6. `main` builds once and promotes automatically to dev and SIT.
7. Pre-prod and prod are deployed by approval; prod only from a release tag.

## 3. End-to-end pipeline

```mermaid
flowchart TD
    A[Push to feature branch] --> B[Merge request]
    B --> C[Merge to main]
    C --> D[Build pipeline<br/>lint · tests · SAST · secrets · deps<br/>cfn-lint · cfn-guard]
    D --> E[Build 3 images<br/>push to ECR as sha tag]
    E --> F[Amazon Inspector scan]
    F --> G{EventBridge gate<br/>critical CVEs?}
    G -- yes --> H[Block deploy<br/>SNS alert]
    G -- no --> I[API destination<br/>triggers GitLab deploy pipeline]
    I --> J[CloudFormation change set + deploy]
    J --> K[helm upgrade --atomic --wait]
    K --> L[Post-deploy verification]
    L --> M[dev → SIT → pre-prod → prod]
```

### Stages

| Stage | Jobs |
|---|---|
| `validate` | ruff, pytest, GitLab SAST, secret detection, dependency scanning, cfn-lint, cfn-guard |
| `build` | `docker build` for `fraud-scoring`, `fraud-alert`, `fraud-analytics-ui`; container scanning; push to ECR with tag `sha-<commit>` |
| `package` | `aws cloudformation package` uploads nested templates to the artifact bucket |
| `plan` | Create change set; publish summary to the merge request / job log |
| `deploy` | Execute change set; `helm upgrade --install` for the UI |
| `verify` | Health checks, end-to-end business tests, bake period (see [NOTIFICATIONS.md](NOTIFICATIONS.md)) |
| `notify` | SNS email with result |
| manual | `platform-up`, `platform-down`, `helm-rollback`, `destroy-all` |
| scheduled | Nightly `platform-down`, weekly drift detection |

## 4. Security gate (EventBridge)

1. A new image is pushed to ECR.
2. Amazon Inspector scans it and emits a scan-complete event.
3. An EventBridge rule evaluates the finding counts.
4. **Critical findings:** deployment is blocked and SNS emails the team the image tag and CVE list.
5. **No critical findings:** an EventBridge **API destination** calls the GitLab pipeline trigger API with `IMAGE_TAG`. The GitLab token is stored in an EventBridge **connection** (Secrets Manager).

Result: nothing reaches EKS or Lambda without passing a vulnerability scan.

## 5. Build once, deploy many

Images are built once on `main` and the **same image tag** is promoted through every environment. Nothing is rebuilt between SIT and prod, so what was tested is exactly what is released. Feature-branch images never reach pre-prod or prod.

## 6. Environment promotion

| Environment | Trigger | Verification |
|---|---|---|
| dev | Automatic on merge to `main` | Health checks + smoke test |
| SIT | Automatic after dev passes | Integration tests |
| pre-prod | Manual approval | Load test, security checks, 10-minute bake |
| prod | Release tag `v*` + manual approval + change set review | Smoke test, 10-minute bake, monitoring |

Details per environment are in [ENVIRONMENTS.md](ENVIRONMENTS.md).

## 7. Helm deployment

```bash
helm upgrade --install fraud-analytics-ui ./helm/fraud-analytics-ui \
  --namespace fraud --create-namespace \
  --set image.tag=$IMAGE_TAG \
  -f helm/fraud-analytics-ui/values-$ENV.yaml \
  --atomic --wait --timeout 5m --history-max 10
```

- `--wait` waits for pods to pass readiness probes.
- `--atomic` rolls back automatically if the release fails.
- Helm does not pull images itself: it updates the Deployment, and the EKS node pulls the image from ECR using its IAM role.

## 8. GitLab settings

- Protected branch `main` (merge: Maintainers, push: No one, force push off).
- Protected tags `v*`.
- Protected environments `preprod` and `prod`.
- Separate OIDC IAM role per environment, so the dev role cannot change prod.
- CI/CD runs on a GitLab Runner on the developer machine (Docker executor) to avoid shared-runner minute limits.
