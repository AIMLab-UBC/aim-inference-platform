# AIM inference platform

The GPU inference behind cPathPortal's **AI Region Process** panel and
**Batch AI**. It runs as microservices: an HTTP **gateway**, a Redis Streams
queue, and one containerised **worker** per model, each scaled by Kubernetes
(KEDA) from its own queue depth.

This repo holds the platform: the gateway, the shared worker runtime and the
cluster manifests. Each model, and the tissue-detection API, lives in its own
repo and builds its image on top of the runtime published here.

| Repo | What |
|---|---|
| `aim-inference-platform` (this one) | gateway, shared runtime (`worker-base` image), Kubernetes manifests |
| `aim-inference-worker-deepliif`, `-hovernet`, `-ec`, `-pdac` | one model each, `FROM worker-base` |
| `aim-inference-worker-template` | starting point for a new model |
| `aim-inference-tissue-api` | SAM3 slide-mask and tissue-region helpers |

## Layout

| Where | What |
|---|---|
| `inference_platform/` | shared runtime: job store, stream broker, registry, settings, metrics, GPU budget |
| `gateway/` | FastAPI service the portal talks to |
| `worker/` | worker loop, model loader, inference core, stub model, `templates/` (annotated model template, worker manifest) |
| `models/` | `BaseAIModel`, the model registry, and the model weights (Git LFS) |
| `slide_region.py`, `progress_report.py`, `auto_batch.py`, `config.py`, `src/` | helpers baked into `worker-base` and used by the model repos |
| `docker/` | `Dockerfile` (targets `gateway`, `worker-stub`, `worker-base`) and `build.sh` |
| `deploy/k8s/` | Kustomize base and the `k3s-local`, `prod-gpu`, `dev-cpu` overlays; `addons/` pins KEDA and the NVIDIA device plugin; `argocd/` is the Argo CD application |
| `deploy/docker-compose*.yml` | the same services without Kubernetes |
| `deploy/azure-devops/` | build agent and pipeline bootstrap |
| `scripts/new_model.py` | adds a new model's Deployment and config sections |
| `tests/` | unit and loop tests; no GPU needed |

## Quick start

```bash
make test                                            # no GPU needed
docker compose -f deploy/docker-compose.dev.yml up   # redis + gateway + stub worker
kubectl kustomize deploy/k8s/overlays/k3s-local      # render what Argo CD applies
```

## How changes reach the cluster

Changes reach `main` only through pull requests: push a branch and open a
pull request. What a merge into `main` then sets off:

- **Manifests and config** (`deploy/k8s/`): Argo CD application
  `aim-inference` tracks `main`, path `deploy/k8s/overlays/k3s-local`. Sync it
  by hand after a push.
- **Shared runtime**: a push to `main` that touches `docker/`, `worker/`,
  `inference_platform/`, `src/` or the root helpers runs the Azure DevOps
  pipeline `worker-base` (`azure-pipelines.yml`), which publishes
  `aimlabacr.azurecr.io/aimlab/aim-inference-worker-base:main`. The tissue API
  pipeline rebuilds after it; re-run the model pipelines to pick it up.
- **Gateway**: built here with `docker/build.sh` and loaded into k3s
  (`make k8s-import-images`).

## Documentation

| Topic | Document |
|---|---|
| Whole system: portal, CI/CD, cluster, operations | [`docs/CPATHPORTAL_PLATFORM.md`](docs/CPATHPORTAL_PLATFORM.md) |
| Gateway, queue and worker design; runbook | [`docs/MICROSERVICES_ARCHITECTURE.md`](docs/MICROSERVICES_ARCHITECTURE.md) |
| Adding a model, step by step | [`docs/ADDING_A_MODEL.md`](docs/ADDING_A_MODEL.md) |
| Cluster manifests and day-2 flow | [`deploy/k8s/README.md`](deploy/k8s/README.md) |
| Build agent and pipelines | [`deploy/azure-devops/README.md`](deploy/azure-devops/README.md), [`docs/CI_CD_SETUP_TUTORIAL.html`](docs/CI_CD_SETUP_TUTORIAL.html) |
| Roadmaps and design references | [`docs/AWS_DEPLOYMENT_ROADMAP.md`](docs/AWS_DEPLOYMENT_ROADMAP.md), [`docs/DEPLOYMENT_GUIDE.md`](docs/DEPLOYMENT_GUIDE.md), [`docs/AI_OVERLAY_OPTIMIZATION.md`](docs/AI_OVERLAY_OPTIMIZATION.md) |

This repo was called `extract_areas` until November 2026. Some names still
carry that: the Azure DevOps service connection `github-extract-areas` and the
Argo CD repository secret `repo-extract-areas`.
