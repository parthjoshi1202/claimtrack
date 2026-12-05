# ClaimTrack on Kubernetes (local, kind)

The same ClaimTrack API that runs on ECS Fargate, running on a local Kubernetes cluster.

## What's here
| File | What it creates |
|---|---|
| `kind-config.yml` | 1-node kind cluster; maps node port 30080 to localhost:8080 |
| `postgres.yml` | Postgres 16 as a StatefulSet with a 1 GiB PersistentVolume, plus a headless Service (`postgres`) |
| `api.yml` | API Deployment (2 replicas, rolling update with `maxUnavailable: 0`), readiness `/ready` (checks the DB) and liveness `/health`, plus a ClusterIP Service |
| `ingress.yml` | Ingress rule: `/` → `claimtrack-api` Service, handled by Traefik |

Traffic path: `localhost:8080 → kind node :30080 → Traefik → Ingress → claimtrack-api Service → pod :8000 → postgres`

## Run it
```bash
kind create cluster --config k8s/kind-config.yml
kubectl create namespace claimtrack
kubectl -n claimtrack create secret generic claimtrack-db \
  --from-literal=POSTGRES_USER=claimtrack \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -base64 24 | tr -d '/+=')" \
  --from-literal=POSTGRES_DB=claimtrack
kubectl apply -f k8s/postgres.yml

docker build -t claimtrack:dev .
kind load docker-image claimtrack:dev --name claimtrack
kubectl apply -f k8s/api.yml

helm repo add traefik https://traefik.github.io/charts
helm install traefik traefik/traefik --version 43.0.1 -n traefik --create-namespace \
  --set service.spec.type=NodePort --set ports.web.nodePort=30080
kubectl apply -f k8s/ingress.yml

curl localhost:8080/health
```
Run these from the project root. The DB password is generated when the Secret is created and is never stored in git.

## Drills
**A: bad deploy.** `kubectl set image` to a tag that doesn't exist. The new pod fails with `ErrImagePull`; because of `maxUnavailable: 0`, both old pods keep serving and `/health` stays 200. The rollout is stuck, not rolled back; `kubectl rollout undo` restores the previous ReplicaSet in seconds. (On ECS a similar failure took 18 minutes to roll back automatically, and no alarm fired.)

**B: database down.** Scale Postgres to 0. The API pods go `0/1` (readiness fails) but are not restarted (liveness passes); restarts stayed unchanged for about 12 minutes. Traefik returns `503 no available server`. Scale Postgres back to 1 and the API pods return to `1/1` on their own, with no restarts. Claim #1 was still there afterwards, because the data lives on the PersistentVolume.

## Findings
- **Startup race:** with 2 replicas starting together, both ran `create_all`. One pod crashed once with `duplicate key value violates unique constraint ... (claims_id_seq) already exists` and was restarted by Kubernetes. Fix: run database migrations once, as a separate Job, not inside every pod.
- **Drift:** `kubectl set image` and `rollout undo` change the cluster without changing the YML, so the files and the cluster no longer match (kubectl warns about `last-applied-configuration`). Fix: GitOps with Argo CD, the next step.
- **Chart change:** the Traefik chart moved `service.type` to `service.spec.type`, which broke the install command. Fix: pin the chart version (`--version 43.0.1`).

## Screenshots
| | |
|---|---|
| All resources running | ![get all](../docs/screenshots/20-k8s-get-all.png) |
| Drill A: bad image, old pods still serving | ![drill A](../docs/screenshots/21-k8s-bad-rollout-old-pods-serving.png) |
| Drill B: database down, pods not ready but not restarted | ![drill B](../docs/screenshots/22-k8s-readiness-db-down.png) |
| Drill B: 503 while down, then automatic recovery | ![drill B recovery](../docs/screenshots/22-k8s-readiness-db-down2.png) |

## Clean up
```bash
kind delete cluster --name claimtrack