# Postmortem: Simulated Broken Release (`drill-broken`)

## Summary
On December 1, 2026, a deliberate failure drill deployed image tag `drill-broken` (whose `/health` endpoint returned HTTP `500`) to `claimtrack-dev` via local `terraform apply`. AWS Application Load Balancer health checks detected the failing replacement tasks (`HTTP 500`), CloudWatch fired the `claimtrack-dev-no-healthy-tasks` alarm via SNS, and the Amazon ECS deployment circuit breaker automatically tripped after 3/3 failed tasks and rolled the service back to the previous healthy task definition (`ecs-svc/3938465211562284091`) with zero customer downtime.

## Impact
- **Service availability:** Zero downtime (`0%` dropped production requests). Because `deployment_minimum_healthy_percent = 100` was configured on the ECS service, the existing healthy task remained registered and serving `200 OK` on `/health` throughout the entire rollout and rollback.
- **Data loss:** None (stateless Fargate container; Aurora PostgreSQL cluster unaffected).
- **Cost impact:** ~$0.00 incremental cost. CloudWatch alarms cost $0.10/alarm/month ($0.40/month total for 4 alarms) prorated only while active, and the dev stack is torn down nightly.

## Timeline (EST / UTC-5)
- **00:05 EST (05:05 UTC)** — Baseline stack deployed from `main`; initial CloudWatch alarms transitioned from `INSUFFICIENT_DATA` to `OK` (`claimtrack-dev-no-healthy-tasks` fired initial missing-data `ALARM` during bootstrap at 00:05 EST and cleared to `OK` at 00:13 EST once the baseline task became healthy).
- **00:54 EST (05:54 UTC)** — Pushed `:drill-broken` image (`/health` returning HTTP `500`) to ECR and ran `terraform apply -var="image_tag=drill-broken"`. ECS deployment `ecs-svc/8156998912669596608` started.
- **00:55 EST (05:55 UTC)** — Verified `curl -i $URL/health` continued returning `HTTP/1.1 200 OK` from the existing healthy task while the new task spun up.
- **00:56 – 01:03 EST (05:56 – 06:03 UTC)** — Replacement task `55b6309c13df4666ae58ad452d832c96` failed ALB target group health checks (`reason Health checks failed with these codes: [500]`), drained, and stopped.
- **01:09 – 01:11 EST (06:09 – 06:11 UTC)** — Subsequent replacement task `e9a1ba924ae34661b8fc0e96586a7509` also failed ALB health checks with HTTP `500`, deregistered, and stopped.
- **01:12 EST (06:12 UTC)** — ECS deployment circuit breaker tripped (`3/3 failed tasks`), marked deployment `ecs-svc/8156998912669596608` as `FAILED`, and automatically rolled back to previous healthy deployment `ecs-svc/3938465211562284091`.
- **Post-Drill** — Re-ran GitHub Actions `Deploy` workflow from `main` to reconcile Terraform state drift (`image_tag` reset from `drill-broken` back to `main` commit SHA).

## How It Was Detected
1. **ALB Target Group Health Checks:** Repeated HTTP `500` responses on `/health` prevented replacement tasks in `claimtrack-dev-tg` from passing health checks (`Health checks failed with these codes: [500]`).
2. **ECS Deployment Circuit Breaker:** Monitored consecutive replacement task health-check failures (`3/3 failed tasks`) and automatically triggered a rollback without human intervention.
3. **CloudWatch Alarms & SNS Notifications (`claimtrack-alerts`):** Verified end-to-end email delivery for `ALARM` and `OK` state transitions on `claimtrack-dev-no-healthy-tasks` (8-minute detection-to-recovery cycle during initial task startup).

## Root Cause
The `drill-broken` container image introduced a regression in `/health` that returned HTTP `500` on every request, and `terraform apply` was run directly from a local workstation, bypassing CI/CD pull-request checks and immutable commit-SHA deployments.

## What Worked
- **ECS Deployment Circuit Breaker (`enable = true`, `rollback = true`):** Automatically detected 3 consecutive failed tasks and rolled back to deployment `ecs-svc/3938465211562284091` in 18 minutes (00:54 to 01:12 EST) with zero manual intervention.
- **Zero-Downtime Rolling Deployment Guardrails (`deployment_minimum_healthy_percent = 100`, `deployment_maximum_percent = 200`):** Kept 1 healthy task active throughout the failed rollout (`Healthy Hosts = 1` on the CloudWatch dashboard), preventing any user-facing outage.
- **Persistent Bootstrap SNS Topic (`claimtrack-alerts`):** Kept the email subscription confirmed across nightly dev stack teardowns so `ALARM` and `OK` emails delivered immediately.

## What Didn't (Terraform State vs. Runtime Reality Gap)
After the ECS circuit breaker rolled back the live service to the previous healthy task definition (`ecs-svc/3938465211562284091`), **Terraform's remote state file in S3 still recorded `image_tag = "drill-broken"`**. Running `terraform apply` again without resetting the tag would have re-deployed the broken image. Re-running the GitHub Actions `Deploy` workflow from `main` was required to reconcile Terraform state with runtime reality.

## Action Items
- **Shift-left container `/health` smoke test in CI (`ci.yml`):** Start the built container inside GitHub Actions and verify `curl -f http://localhost:8000/health` returns `200` before allowing PR merges or pushing deployable tags, catching broken health endpoints before traffic ever shifts.
- **Enforce CI/CD-only deployments:** Restrict `terraform apply` strictly to the `Deploy` workflow on `main` using immutable commit-SHA image tags and automated post-deploy `/health` verification.
- **Keep alerting stateful in `infra/bootstrap`:** Maintain the SNS topic and confirmed subscriptions in bootstrap outside the ephemeral nightly-destroyed dev environment.