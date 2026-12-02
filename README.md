# ClaimTrack

A small insurance-claims API (FastAPI + PostgreSQL) deployed to AWS with Terraform, GitHub Actions, security and cost gates, CloudWatch alarms, an AI plan reviewer, and a tested rollback.

The app is deliberately simple. The point of the project is everything around it: infrastructure as code, a gated CI pipeline, safe deploys, monitoring, and a failure drill with a written postmortem.

![Architecture](docs/architecture.png)

Editable source: [`docs/architecture.drawio`](docs/architecture.drawio) (open in diagrams.net).

**Demo video:** [Watch the walkthrough on YouTube](https://youtu.be/VNoUe6sEFIw)

---

## What it does

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Health check used by the ALB and the smoke test |
| POST | `/claims` | Create a claim |
| GET | `/claims/{id}` | Read a claim |
| PATCH | `/claims/{id}` | Update a claim's status |

## Stack

| Layer | Choice |
|---|---|
| App | Python, FastAPI, uvicorn, SQLAlchemy (`postgresql+psycopg`), pytest |
| Container | Docker, ARM64 image built on GitHub's `ubuntu-24.04-arm` runner |
| Compute | ECS Fargate (ARM64, 0.25 vCPU / 0.5 GB) behind an Application Load Balancer |
| Database | Aurora Serverless v2 PostgreSQL (min 0 ACU, auto-pauses after 5 min idle) |
| Secrets | SSM Parameter Store SecureString (DB password), read by the task at start |
| Registry | Amazon ECR, immutable tags (git SHA) |
| IaC | Terraform modules `network`, `database`, `service`; S3 backend with native lockfile (`use_lockfile`) |
| CI/CD | GitHub Actions |
| Monitoring | CloudWatch logs, dashboard, 4 alarms → SNS email |
| AI review | Amazon Bedrock (Nova Lite, `us.amazon.nova-lite-v1:0`) reviews the Terraform plan on every PR |

## CI/CD

**`ci.yml` (every pull request).** Branch protection on `main` requires all 6 checks:

1. **test**: pytest
2. **plan**: `terraform plan`
3. **Checkov**: IaC security scan
4. **Trivy**: security scan
5. **Infracost**: monthly cost estimate posted on the PR
6. **Bedrock**: the plan is sent to Bedrock (Nova Lite) and an AI review is posted on the PR

**`deploy.yml` (manual `workflow_dispatch`, main only).** Build the ARM64 image → push to ECR tagged with the git SHA → `terraform apply` → smoke test. Merging does **not** deploy; deploys are deliberate.

The smoke test calls `/health`, then runs the claim lifecycle against the live ALB: POST a claim, GET it back, PATCH its status.

**`nightly-destroy.yml` (04:00 UTC).** Destroys the dev environment every night so nothing costs money while idle. Bootstrap (state bucket, SNS topic, CI users) is never destroyed.

### Why IAM users instead of OIDC

The plan was GitHub OIDC with no stored keys. The AWS account sits under an AWS-managed SCP (`DenyIAMRestrictedActions`) that denies `iam:*Provider*`, so the OIDC identity provider can't be created. The fallback is two narrowly scoped IAM users:

| User | Permissions | Keys stored as |
|---|---|---|
| `claimtrack-gha-plan` | ReadOnlyAccess + writes to `*.tflock` in the state bucket + Bedrock invoke | Repository secrets (PRs need them) |
| `claimtrack-gha-deploy` | PowerUserAccess + IAM limited to `claimtrack-*`; `iam:PassRole` only to ECS tasks | `aws-deploy` environment secrets, usable from `main` only |

If the SCP is lifted, moving to OIDC means one identity provider plus two role trust policies; the workflows only change their credentials step.

## Deploy safety

- ECS deployment circuit breaker with **automatic rollback**.
- `minimum_healthy_percent = 100`, `maximum_percent = 200`: the old task keeps serving until a new one passes ALB health checks.
- Immutable SHA image tags: every deploy maps to an exact commit, and rollback targets a known image.

Tested with a deliberately broken image. See [the postmortem](docs/postmortem.md).

## Monitoring

CloudWatch dashboard plus 4 alarms, all sending to the SNS topic `claimtrack-alerts` (email on ALARM and OK):

| Alarm | Watches |
|---|---|
| `claimtrack-dev-app-5xx-errors` | 5xx responses from the app through the ALB |
| `claimtrack-dev-no-healthy-tasks` | Target group has no healthy targets |
| `claimtrack-dev-slow-responses` | ALB target response time |
| `claimtrack-dev-high-cpu` | ECS service CPU |

The SNS topic lives in bootstrap, so the email subscription survives the nightly destroy.

## Security scanning

Checkov's first run reported **47 findings**. 11 were fixed:

- Descriptions on 5 security group rules
- ALB `drop_invalid_header_fields = true`
- ECR tag immutability
- RDS `copy_tags_to_snapshot`
- RDS `auto_minor_version_upgrade`
- Default security group locked down (no rules)
- S3 lifecycle rule on the state bucket

The other **36 are skipped inline, each with a written reason** (mostly items that need a domain/certificate, add cost with no benefit in a dev demo, or conflict with nightly destroy).

## Rollback drill results (Dec 1, 2026)

| | |
|---|---|
| Detection | First failed ALB health check ~2 min after deploy |
| Automatic rollback | 18 min (00:54 → 01:12) |
| User-facing downtime | None: manual `/health` checks stayed 200 |
| Alerting | **No alarm fired** (finding: nothing alerts on a failed deployment) |

Full write-up and action items: [`docs/postmortem.md`](docs/postmortem.md).

## Cost

**Actual AWS spend: $2.64** for the whole build and test period (Cost Explorer).

What keeps it low:

- **Nightly `terraform destroy`** (04:00 UTC): nothing runs while I'm not working on it.
- **No NAT gateway:** avoids ~$33/month per NAT gateway in us-east-2. Fargate tasks run in public subnets with public IPs, and security groups allow inbound only from the ALB. Trade-off: tasks have public IPs (~$3.65/month each for IPv4).
- **Aurora Serverless v2, `min_capacity = 0`, auto-pause after 300 s idle:** compute drops to $0 when idle; only storage is billed.
- **ARM64 (Graviton) Fargate, 0.25 vCPU / 0.5 GB:** about 20% cheaper than x86 for the same size.

## Problems I hit

- **OIDC blocked by an SCP**: switched to two scoped IAM users (above).
- **State locking from a read-only CI user**: the plan user needed write access to `*.tflock` objects only.
- **Terraform drift after the drill**: ECS rolled back outside Terraform, so state pointed at the broken task definition. Fixed by re-running Deploy from `main`.
- **False alarm on first deploy**: `no-healthy-tasks` was in ALARM for ~8 minutes while the first task started (missing data treated as breaching).

## Screenshots (`docs/screenshots/`)

| File | Shows |
|---|---|
| `13-pr-security-cost-gate.png` | PR checks: tests, plan, Checkov, Trivy, Infracost |
| `14-finished-deploy-run.png` | Successful deploy run, including the smoke test |
| `15-nightly-destroy-scheduled.png` | Nightly destroy workflow on schedule |
| `16-dashboard-during-drill.png`, `16-dashboard-during-drill2.png` | CloudWatch dashboard during the rollback drill |
| `17-alarm-email.png` | SNS alarm emails (ALARM/OK during the first deploy) |
| `18-ecs-rollback-events.png`, `18-ecs-rollback-events2.png` | ECS events: circuit breaker trips and rolls back |
| `19-bedrock-pr-review.png` | Bedrock AI review comment on a PR |

## What's next

- Kubernetes version: kind → EKS with Argo CD and kube-prometheus-stack