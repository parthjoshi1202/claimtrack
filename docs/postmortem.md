# Postmortem: broken image deploy and automatic rollback (planned drill)

**Date:** Dec 1, 2026 · **Environment:** dev (us-east-2) · **Type:** planned failure drill
**Impact:** none to users · **Duration of bad deployment:** 18 min (00:54 → 01:12 EST)

## Summary

I deployed an image that returns HTTP 500 on purpose to test the deploy safety net. The ECS circuit breaker detected that the new tasks never became healthy and rolled back to the previous deployment automatically. The old task kept serving throughout, so `/health` stayed 200.

The rollback worked. Two things did not go well: it took 18 minutes, and **no alarm or notification fired at any point**. A real failed deploy would only have been noticed by someone watching the console.

## Root cause

Intentional. The image tag `drill-broken` makes the app return 500 on `/health`, so the ALB health checks fail.

## Timeline (EST)

| Time | Event |
|---|---|
| 00:04–00:13 | (Before the drill) Normal first deploy. Alarm emails: high-cpu OK, slow-responses OK, app-5xx-errors OK; **no-healthy-tasks ALARM at 00:05, OK at 00:13** |
| 00:54 | `terraform apply -var image_tag=drill-broken` starts deployment `ecs-svc/8156998912669596608` |
| ~00:56 | First new task (`55b6309c…`) fails ALB health checks with `[500]` and is stopped |
| 00:56–01:12 | ECS replaces failing tasks (incl. `e9a1ba92…`); each fails health checks. Old task keeps serving |
| 01:12 | Circuit breaker trips (3/3 failed tasks) and rolls back to `ecs-svc/3938465211562284091` |
| 01:12+ | Service stable on old deployment. Terraform state now out of sync with ECS |
| later | Re-ran **Deploy** from `main` to bring state and service back in line |

No alarm emails arrived between 00:54 and 01:12.

## What went well

- `minimum_healthy_percent = 100` kept the old task in service: manual `/health` checks returned 200 throughout.
- The circuit breaker detected the failure and rolled back with no human action.
- Immutable SHA tags meant the rollback target was an exact, known image.

## What went wrong

1. **No alert on a failed deployment.** None of the 4 alarms fired, and that is by design:
   - `no-healthy-tasks`: the old task stayed healthy, so there was always ≥1 healthy target.
   - `app-5xx-errors`: health checks go from the ALB straight to the targets; they are not client requests, so they don't count as 5xx responses. No users hit the new tasks because they never became healthy.
   - CPU and latency were normal.

   The alarms watch *the running service*, not *deployments*. A deploy can fail silently.
2. **Rollback took 18 minutes.** Each replacement task needs several failed health checks before it is stopped, and the circuit breaker needs 3 failures. With these settings that adds up.
3. **Terraform drift.** The rollback happened outside Terraform, so state pointed at the broken task definition until I re-ran Deploy.
4. **False alarm at first deploy (00:05–00:13).** `no-healthy-tasks` went to ALARM while the first task was starting, because missing data at startup was treated as breaching.

## Action items

| # | Action | Fixes |
|---|---|---|
| 1 | EventBridge rule on ECS `SERVICE_DEPLOYMENT_FAILED` → SNS `claimtrack-alerts` | Silent failed deploy |
| 2 | Alarm on `UnHealthyHostCount > 0` for the target group | Failing new tasks not visible |
| 3 | Tune health check (interval, unhealthy threshold) and container start period to cut detection time | 18-min rollback |
| 4 | Make the deploy workflow wait for service stability and fail the run if ECS rolls back | Drift + nobody notices |
| 5 | Set `treat_missing_data = notBreaching` (or add a startup grace) on `no-healthy-tasks` | False alarm on first deploy |
| 6 | Repeat the drill after 1–5 and record the new detection and rollback times | Verify the fixes |

## Lessons

A rollback that works but nobody hears about is only half a safety net. Alarms on service health are not the same as alerts on deployment health; you need both.