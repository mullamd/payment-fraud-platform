# Build Guide: Step by Step

A learning guide for building this project from scratch. Each step explains **what** we did, **how** to do it, and **why** it matters in a real engineering team. It is updated as the project grows.

> Commands are for **Windows PowerShell** unless noted. Replace `<your-group>` with your GitLab group path.

---

## Progress

| # | Step | Status |
|---|---|---|
| 0 | Prepare your computer | ✅ Done |
| 1 | Create the GitLab project | ✅ Done |
| 2 | Set up Git locally and push `main` | ✅ Done |
| 3 | Protect `main` and configure merge requests | ✅ Done |
| 4 | First feature branch: project documentation | ✅ Done |
| 5 | Starter CI/CD pipeline (`.gitlab-ci.yml`) | ✅ Done |
| 6 | Merging in practice: rebase, squash, clean up | ✅ Done |
| 7 | Project structure and dependencies | ✅ Done |
| 8 | Local Kafka and DynamoDB in Docker | Not needed: tests use stand-ins, and the rehearsal runs without Kafka |
| 9 | Transaction simulator | ✅ Done |
| 10 | Fraud rules engine and unit tests | ✅ Done |
| 11+ | Lambdas, CloudFormation, pipelines, portal, AI agent | ✅ Done |
| Later | ML model beside the rules | Planned |

This guide covers steps 0 to 6, the GitLab basics. Everything after that, with the AWS steps 1 to 19, is in the [deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md).

---

## Step 0: Prepare your computer

### What
Install the tools and create an isolated Python environment for the project.

| Tool | Why we need it |
|---|---|
| Git | Version control |
| Docker Desktop | Run Kafka, DynamoDB Local, and our services locally for free |
| AWS CLI v2 | Talk to AWS from the terminal and the pipeline |
| Python 3.12 | Language for all services. AWS Lambda no longer supports old versions such as 3.8 |
| VS Code | Editor |

### How

**Check what is installed:**
```powershell
git --version
docker --version
aws --version
python --version
```

**Install Python 3.12** from [python.org](https://www.python.org/downloads/) (tick **Add python.exe to PATH**) or:
```powershell
winget install -e --id Python.Python.3.12 --source winget
```
`--source winget` avoids the Microsoft Store source and its extra agreement prompt.

**Create a virtual environment inside the project folder:**
```powershell
cd <path-to>\payment-fraud-platform
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version
Get-Command python   # must point to ...\payment-fraud-platform\.venv\Scripts\python.exe
```

### Why
- A **virtual environment** (`.venv`) keeps this project's packages separate from every other project on your machine. Two projects can use different versions of the same library without conflict.
- `py -3.12` uses the Windows Python launcher to pick an exact version, even when several versions are installed.
- `Get-Command python` proves which Python is really running. Checking only the version number is not enough when two installs have the same version.

### Common problems and fixes

| Problem | Cause | Fix |
|---|---|---|
| `.venv` created in the wrong folder | Terminal was in your home folder when you ran `venv` | `cd` into the project first, then create it |
| `running scripts is disabled on this system` | PowerShell blocks scripts by default | Temporary: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`. Permanent for your user only: `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` |
| `python` still opens an old version | The old version is listed first in the **system** PATH, which Windows checks before the user PATH | Remove the old Python folders from **System variables → Path** (needs admin), then reopen terminals |
| VS Code shows another project's Git branch | The parent folder with many projects is open | **File → Open Folder** and open only this project |

**VS Code tip:** `Ctrl+Shift+P` → **Python: Select Interpreter** → choose `.venv\Scripts\python.exe`. New terminals then activate the environment automatically.

---

## Step 1: Create the GitLab project

### What
An empty, private GitLab project inside a group.

### How
GitLab → **New project** → **Create blank project**:

| Field | Value | Why |
|---|---|---|
| Project name | `payment-fraud-platform` | |
| Group / namespace | your group | Keeps related projects together and allows group-level permissions |
| Visibility | Private (make Public when ready to share) | Work in progress stays private |
| Initialize repository with a README | **Unchecked** | We push an existing local repository. A README created by GitLab would make the first push conflict |
| Enable SAST / Secret Detection | **Unchecked** | These commit GitLab's own CI file. We add these scans in our own pipeline later |

### Why
Creating the project empty means **your local repository is the starting point** and the first push sets up `main` cleanly.

> **Watch out:** a group's *display name* and its *URL path* can differ (for example a name of `cloud-engineering-lab` with a path of `cloud-engineering-lab1`). Always copy the URL from the project page.

---

## Step 2: Set up Git locally and push `main`

### What
Turn the folder into a Git repository, ignore files that must never be committed, connect it to GitLab, and push the first commit.

### How
```powershell
git init -b main
git remote add origin https://gitlab.com/<your-group>/payment-fraud-platform.git
git add .gitignore README.md
git commit -m "chore: initialize repository with README and .gitignore"
git push -u origin main
```

Check it worked:
```powershell
git status -sb        # should show: ## main...origin/main
git check-ignore .venv # should print .venv (it is ignored)
```

### Why
- `git init -b main` names the first branch `main` instead of the old default `master`.
- **`.gitignore`** stops `.venv`, secrets (`.env`, keys), caches, and large build files from ever being committed. Leaking a secret into Git history is one of the most common security incidents, and removing it afterwards is hard.
- `-u` (upstream) links local `main` to `origin/main`, so later you can just type `git push` and `git pull`.
- Commit messages follow **Conventional Commits** (`chore:`, `docs:`, `feat:`, `fix:`), which makes history readable and allows automatic release notes.

> The warning `LF will be replaced by CRLF` is normal on Windows. We add a `.gitattributes` file in Step 5 to keep line endings consistent, which matters because the pipeline runs shell scripts on Linux.

---

## Step 3: Protect `main` and configure merge requests

### What
Make `main` impossible to change except through a reviewed merge request.

### How

**Settings → Repository → Protected branches**, branch `main`:

| Setting | Value |
|---|---|
| Allowed to merge | Maintainers |
| Allowed to push and merge | **No one** |
| Allowed to force push | **Off** |

**Settings → Merge requests:**

| Setting | Value |
|---|---|
| Merge method | Merge commit with semi-linear history |
| Enable "Delete source branch" by default | On |
| Squash commits when merging | Encourage |
| All threads must be resolved | On |
| Pipelines must succeed | Turned on in Step 6, after the pipeline exists on `main`. Turning it on earlier blocks every merge, because branches without a pipeline can never "succeed" |

> Do not confuse **Settings → Merge requests** (configuration) with the **Merge requests** list in the main menu.

### Why

| Setting | Reason |
|---|---|
| Push: No one | Every change to `main` must go through a merge request, so it is reviewed and tested. This is the core control in regulated companies such as banks |
| Force push: Off | A force push can rewrite or erase history. History is the audit trail and must never be changed |
| Merge: Maintainers | Only trusted members can approve changes into the release branch |
| Semi-linear history | Merges are only allowed when the branch is up to date with `main`, so what you tested is what gets merged |
| Squash | One clean commit per feature on `main` |
| Delete source branch | Keeps the repository tidy; feature branches are short-lived |
| Threads resolved | A reviewer's question cannot be ignored before merging |

---

## Step 4: First feature branch: project documentation

### What
Create the design documents on a feature branch, then merge them into `main` through a merge request.

### How
```powershell
git switch -c feature/PFP-001-project-docs   # create and switch to a new branch
# ... add docs/ ...
git add docs
git commit -m "docs: add architecture, workflow, environments, notifications and cost plan"
git push -u origin feature/PFP-001-project-docs
```
Then in GitLab:
1. Open the **Create merge request** link printed by `git push` (or the banner on the project page).
2. Title: the commit message. Description: what changed and why.
3. Review the **Changes** tab.
4. Click **Merge**. The source branch is deleted automatically.

Update your local `main` afterwards (see Step 6 for why `-D` is needed after a squash merge):
```powershell
git switch main
git pull
git branch -D feature/PFP-001-project-docs
```

### Why
- **Branch naming** `feature/<ticket>-<short-description>` links work to a ticket and tells everyone what the branch is for.
- **One branch per task** keeps changes small, which makes reviews faster and problems easier to roll back.
- The **merge request** is where review, discussion, and (later) automated checks happen before anything reaches `main`.
- **Documentation first:** agreeing on the design before writing code avoids expensive rework and gives reviewers and new team members context.

### How the feature-branch workflow works

```mermaid
gitGraph
    commit id: "init"
    branch feature/PFP-001-project-docs
    checkout feature/PFP-001-project-docs
    commit id: "docs"
    checkout main
    merge feature/PFP-001-project-docs id: "MR !1"
    branch feature/PFP-002-ci-pipeline
    checkout feature/PFP-002-ci-pipeline
    commit id: "pipeline"
    checkout main
    merge feature/PFP-002-ci-pipeline id: "MR !2"
```

Every future step follows the same loop:

1. `git switch main` and `git pull` (start from the latest `main`)
2. `git switch -c feature/PFP-xxx-description`
3. Make changes, commit, push
4. Open a merge request, review, merge
5. Back to step 1

---

## Step 5: Starter CI/CD pipeline (`.gitlab-ci.yml`)

### What
A first GitLab pipeline that checks every change automatically. It starts small and grows into the full pipeline described in [WORKFLOW.md](WORKFLOW.md).

| Job | Stage | Runs when |
|---|---|---|
| `lint:yaml` | validate | Always: checks every YAML file |
| `secret_detection` | test | Always: GitLab scans for leaked passwords, keys, tokens |
| SAST | test | Automatically once source code exists |
| `lint:python` (ruff) | validate | Once `.py` files exist |
| `test:unit` (pytest + coverage) | test | Once tests exist |
| `validate:cloudformation` (cfn-lint) | validate | Once `infra/` templates exist |

### How
1. Create a branch from `main`: `git switch -c feature/PFP-002-ci-pipeline`
2. Add `.gitlab-ci.yml` and `.yamllint.yml` in the **repository root**.
3. Check the YAML locally before pushing (same check the pipeline runs):
   ```powershell
   python -m pip install yamllint
   python -m yamllint --strict -c .yamllint.yml .
   ```
4. Commit, push, open a merge request, and watch **Build → Pipelines**.

Key parts of the file:

```yaml
workflow:            # one pipeline per change, no duplicates
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_COMMIT_BRANCH && $CI_OPEN_MERGE_REQUESTS
      when: never
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
    - if: $CI_COMMIT_TAG
    - if: $CI_COMMIT_BRANCH =~ /^(feature|hotfix)\//

include:             # GitLab-maintained security scanners (free tier)
  - template: Jobs/Secret-Detection.gitlab-ci.yml
  - template: Jobs/SAST.gitlab-ci.yml

lint:python:
  rules:
    - exists: ["**/*.py"]   # job switches on by itself when code appears
```

### Why

| Decision | Reason |
|---|---|
| File name `.gitlab-ci.yml` in the root | GitLab only looks for this exact name and location. Another name means no pipeline runs |
| Start the pipeline early | Every change is checked from day one, so problems are caught when they are small |
| `workflow: rules` | Without them, a push to a branch with an open merge request starts two pipelines (branch + MR), wasting minutes |
| `rules: exists` | Jobs for code that does not exist yet are skipped instead of failing |
| Secret detection on every change | Leaked credentials are one of the most common and costly security incidents |
| Stages defined up front (build, deploy, verify, notify) | Later steps just add jobs to existing stages |
| `interruptible: true` | A new push cancels the outdated pipeline |

As the pipeline grows, `.gitlab-ci.yml` stays the entry point and job definitions move into a `ci/` folder using `include: local:`.

> **Runners:** gitlab.com provides free shared runners (400 minutes per month on the free tier). Some new accounts must verify their identity before shared runners work. If jobs stay *pending*, verify the account or register your own runner.

---

## Step 6: Merging in practice: rebase, squash, clean up

### What
What actually happens when you merge several merge requests, and how to keep your local repository in sync afterwards.

### Rebase: "Fast forward merge is not possible. Please rebase."

If `main` changes after you create your branch (because another merge request was merged first), GitLab blocks the merge:

```
Merge blocked: Fast forward merge is not possible. Please rebase.
The source branch is 2 commits behind the target branch.
```

**Fix:** click **Rebase** on the merge request, wait for the pipeline, then **Merge**.

- **Rebase** replays your commits on top of the latest `main` and **runs the pipeline**.
- **Rebase without pipeline** skips the checks. Avoid it: the whole point is to test your change together with the latest `main`.

**Why:** with *semi-linear history*, what you tested is exactly what gets merged. It prevents "it worked on my branch" failures caused by someone else's change.

### Squash merge and deleting local branches

With **Squash commits** on, GitLab combines a branch's commits into **one new commit** on `main`. The original commits are not on `main`, so Git cannot tell the local branch was merged:

```powershell
git branch -d feature/PFP-001-project-docs
# error: the branch is not fully merged
```

First confirm the content really is on `main`, then force-delete:

```powershell
git switch main
git pull
git diff --stat origin/main feature/PFP-001-project-docs -- docs   # empty output = identical
git branch -D feature/PFP-001-project-docs
```

`git fetch --prune` also removes references to branches GitLab already deleted.

### Write a useful merge request description

GitLab pre-fills the description from the last commit message. Replace it with a short summary reviewers can act on:

```markdown
## What
One-sentence summary.

## Changes
- file or area: what changed

## Testing
How it was verified (pipeline link, local test, screenshot).
```

### Turn on "Pipelines must succeed"

Once `.gitlab-ci.yml` is on `main`: **Settings → Merge requests → Merge checks → Pipelines must succeed → Save changes**. Leave *Skipped pipelines are considered successful* unchecked. From now on nothing reaches `main` unless the pipeline passes.

**Why only now:** a branch that has no `.gitlab-ci.yml` never gets a pipeline, so its merge request could never be merged if this were turned on earlier.

### Approvals

On the free tier, required approvals are not enforced and you can approve your own merge request. In a real team, someone other than the author approves, and production changes need two approvers (segregation of duties).

---

## Next

The AWS steps, from the first sign-in to the AI agent, continue in the [deployment guide](https://gitlab.com/cloud-engineering-lab1/cloudformation-infra/-/blob/main/docs/DEPLOYMENT-GUIDE.md).
