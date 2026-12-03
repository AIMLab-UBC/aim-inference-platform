# Deployment, CI/CD and operations

How the AIM inference platform runs behind cPathPortal today: what is in the
cluster, how a push becomes a running image, and the commands and open issues
an operator needs. Checked against the live host on 3 December 2026.

Related pages:

| Topic | Document |
|---|---|
| Gateway, queue and worker design; capacity; runbook; gateway API | [`MICROSERVICES_ARCHITECTURE.md`](MICROSERVICES_ARCHITECTURE.md) |
| Adding a model, step by step | [`ADDING_A_MODEL.md`](ADDING_A_MODEL.md) |
| Kustomize layout, building a cluster from scratch | [`deploy/k8s/README.md`](../deploy/k8s/README.md) |
| Azure DevOps bootstrap scripts | [`deploy/azure-devops/README.md`](../deploy/azure-devops/README.md) |
| The portal side (Batch AI, how Django calls the gateway, sign-in) | `docs/PORTAL.md`, `docs/AI_INFERENCE_GATEWAY.md` and `docs/ENTRA_SSO.md` in [`AIMLab-UBC/cpathportal`](https://github.com/AIMLab-UBC/cpathportal) |

## 1. At a glance

Everything runs on one Azure VM, `ai-cpathportal` (Ubuntu 24.04, 4× Tesla T4).
The web portal (OMERO, Django, Vue apps) runs directly on the host under
systemd. The AI platform runs in a single-node k3s cluster on the same host.
The portal reaches it over two NodePorts.

```mermaid
flowchart LR
  web["Portal: OMERO.web<br/>Django app aimviewer"]
  runner["aimviewer-batch-runner<br/>(systemd)"]
  slides[("/data/omero/data<br/>slides")]
  models[("/data/models<br/>weights")]

  subgraph k3s["k3s · namespace aim-inference"]
    gw["inference-gateway<br/>NodePort 30080"]
    tissue["tissue-api (SAM3)<br/>NodePort 30800"]
    redis[(redis<br/>jobs + one stream per model)]
    w["worker-pdac · worker-hovernet<br/>worker-ec-cancer · worker-deepliif<br/>0 to 4 pods each (KEDA)"]
    gw --> redis --> w
  end

  web -->|"Bearer GATEWAY_API_TOKEN"| gw
  runner -->|"Bearer GATEWAY_API_TOKEN"| gw
  web --> tissue
  runner --> tissue
  w -. read-only .-> slides
  w -. read-only .-> models
  tissue -. read-only .-> slides
```

The portal's `aimviewer/config.yaml` points at the two NodePorts:

```yaml
AI_GATEWAY:
  URL: http://127.0.0.1:30080     # inference-gateway
  TOKEN: <GATEWAY_API_TOKEN>
AI_BACKENDS:
  general: http://127.0.0.1:30800 # tissue-api (slide masks, tissue regions)
```

The production portal (cpathportal.com, a CPU-only server) runs with
`AI_ENABLED: false` and does not use this platform.

## 2. What runs in the cluster

| Namespace | Component | Image | Notes |
|---|---|---|---|
| `aim-inference` | `inference-gateway` | `aimlab/aim-inference-gateway:dev` (built on the host) | FastAPI. One replica (HPA 1 to 10), NodePort 30080. Job API, model catalogue, overlays, PDF report. |
| | `tissue-api` | `aimlabacr.azurecr.io/aimlab/aim-inference-tissue-api:main` | SAM3 slide masks and tissue regions. Always one pod, which holds one GPU slot. NodePort 30800. Called synchronously. |
| | `redis` | `redis:7.4-alpine` | Job store and one stream per model (`inference:tasks:<model>`), AOF persistence. |
| | `worker-pdac`, `worker-hovernet`, `worker-ec-cancer`, `worker-deepliif` | `aimlabacr.azurecr.io/aimlab/aim-inference-worker-<model>:main` | One GPU slot per pod. KEDA scales each from 0 to 4 pods. Pulled with the `acr-pull` secret, `imagePullPolicy: Always`. |
| `keda` | KEDA 2.16.1 | | One `redis-streams` ScaledObject per worker: stream-length mode, 10 s polling, cooldown 600 s (900 s for PDAC). |
| `argocd` | Argo CD 3.6.1, Image Updater 0.17.0 | | Application `aim-inference`; see [Argo CD](#argo-cd-and-image-updater). |
| `kube-system` | k3s core, NVIDIA device plugin 0.17.1 | | Each T4 is advertised as two `nvidia.com/gpu` slots, so the host offers 8. Workers use `runtimeClassName: nvidia`. |

With nothing queued, all four model workers are at zero pods. The first job
for a model starts a pod, which loads its weights before it takes tasks. Each
GPU process caps itself at 45% of its card (`GPU_MEMORY_FRACTION`), so two
pods can share a T4; the reasoning is in
[`MICROSERVICES_ARCHITECTURE.md`](MICROSERVICES_ARCHITECTURE.md#capacity-and-scaling).

## 3. Storage and secrets

| Mount in the pods | Host path | Used by |
|---|---|---|
| `/slides` (read-only) | `/data/omero/data` | All workers and tissue-api read slides directly. |
| `/models` (read-only) | `/data/models` | All workers and tissue-api. Weights are never baked into images. |
| `/tmp/hf` | `/data/models/hf-cache` (owned by uid 10001) | `worker-pdac` (GigaPath encoder), `tissue-api` (SAM3). |

| Secret | Created by | Contents |
|---|---|---|
| `inference-secrets` | `deploy/k8s/overlays/k3s-local/create-secret.sh`, from `deploy/compose.env` | `HF_TOKEN`, `GATEWAY_API_TOKEN` |
| `acr-pull` | `deploy/k8s/overlays/k3s-local/create-acr-pull-secret.sh`, from `~/.config/aimlabacr-k3s-pull.*` | ACR token `k3s-pull` (read-only) |

Kustomize manages neither secret, so an Argo CD sync never overwrites or
deletes them. `deploy/compose.env` is git-ignored and must never be committed.
The `GATEWAY_API_TOKEN` in it must match `AI_GATEWAY.TOKEN` in the portal's
`config.yaml`.

The `acr-pull` token can read only the repositories listed in its scope map,
`k3s-pull-scope-map`. Every new image repository has to be added to it
([`ADDING_A_MODEL.md`, step 5](ADDING_A_MODEL.md#step-5--let-the-cluster-pull-the-image)).

## 4. CI/CD

### Repositories

All under the GitHub account `AIMLab-UBC`. This repo is public; the others are
private.

| Repository | Contains | Image |
|---|---|---|
| `aim-inference-platform` | Gateway, worker runtime (`worker/`, `inference_platform/`), Kubernetes manifests, Argo CD application | `aim-inference-worker-base` (CI); the gateway image is built on the host |
| `aim-inference-worker-pdac`, `-hovernet`, `-ec`, `-deepliif` | One model each: model code, `requirements.txt`, `Dockerfile` | `aim-inference-worker-<model>` |
| `aim-inference-tissue-api` | SAM3 tissue detector | `aim-inference-tissue-api` |
| `aim-inference-worker-template` | Starting point for a new model | none |

Every model Dockerfile starts
`FROM aimlabacr.azurecr.io/aimlab/aim-inference-worker-base:main` and adds only
its own requirements and code. The shared runtime (queue client, health and
metrics endpoints, overlay writer) lives in the base image, so a model repo
never copies platform code.

### Azure resources

| Resource | Name |
|---|---|
| Resource group | `rg-aim-inference` (eastus2) |
| Container registry | `aimlabacr` → `aimlabacr.azurecr.io/aimlab/*` |
| Azure DevOps | org `aimlabdev`, project `cpathportal` |
| Agent pool | `k3s-host` (self-hosted). Agent `ai-cpathportal-k3s` runs on this VM from `/home/ubuntu/azdo-agent`. Builds need the host's Docker daemon and local disk. |
| Service connection `aim-inference-acr` | Azure Resource Manager, AcrPush. Lets the pipelines log in to ACR and push. |
| Service connection `github-extract-areas` | GitHub OAuth, signed in as **AIMLab-UBC** (the repos' owner): checkout and push webhooks. GitHub lets only the owner of a personal-account repo manage webhooks, so a collaborator's login cannot set up push triggers. The name is from before this repo was renamed. |

No Azure account is signed in on the host. For `az` commands, run `az login`
first (and `az extension add --name azure-devops` for `az pipelines`).

### Pipelines

| Pipeline | Source | Runs on | Pushes |
|---|---|---|---|
| `worker-base` (id 1) | this repo, `azure-pipelines.yml` | a push to `main` that touches `docker/`, `worker/`, `inference_platform/`, `src/`, the shared files in `models/`, the root helpers or the pipeline file | `aim-inference-worker-base:<sha>` and `:main` |
| `worker-pdac`, `worker-hovernet`, `worker-ec`, `worker-deepliif` | the model repo | every push to its `main` | `aim-inference-worker-<model>:<sha>` and `:main` |
| `tissue-api` | `aim-inference-tissue-api` | a push to its `main` (README-only changes excepted), or a finished `worker-base` run | `aim-inference-tissue-api:<sha>-<build id>` and `:main`; then it restarts `deploy/tissue-api`, checks `/health`, and on failure points `:main` back at the previous digest and undoes the rollout |

Each build is one `AzureCLI@2` step on the host agent. It sets a private
`DOCKER_CONFIG` *before* `az acr login`, so the login and the push use the
same credential file, then builds, tags `<sha>` and `:main`, and pushes both.

Three rules follow from this:

- **No pull-request builds.** The pipelines push the mutable `:main` tag that
  running pods pull. A build of unmerged code would replace the live image, so
  every pipeline keeps `pr: none`.
- **`[skip ci]` in a commit message skips the build.** Use it for a change in
  a watched path that needs no rebuild.
- **A `worker-base` build restarts the live tissue API**, because it starts
  the `tissue-api` pipeline. The model pipelines are *not* started; queue them
  by hand to pick up a new base image.

### From a push to a running worker

```mermaid
flowchart LR
  dev([Developer]) -->|merge into main| gh[GitHub<br/>aim-inference-worker-model]
  gh -->|webhook| ado[Azure DevOps<br/>pipeline worker-model]
  ado -->|runs on| agent[Self-hosted agent<br/>pool k3s-host, this VM]
  agent -->|"docker build FROM worker-base:main"| img[(ACR aimlabacr<br/>worker-model:sha and :main)]
  img -->|"next pod start pulls :main<br/>(imagePullPolicy Always)"| k3s[k3s worker-model]
  repo2[aim-inference-platform<br/>deploy/k8s/overlays/k3s-local] --> argo[Argo CD app aim-inference]
  argo -->|"sync (manual)"| k3s
```

Changes reach `main` of this repo only through pull requests. What to do for
each kind of change:

| Change | How it ships |
|---|---|
| Model code or requirements | Merge into `main` of the model repo. The pipeline pushes a new `:main`. The next time KEDA scales the worker up from zero, the pod pulls it. To switch a pool that is running now: `kubectl -n aim-inference rollout restart deploy/worker-<model>` |
| Shared worker runtime | Merge into `main` here. `worker-base` rebuilds the base image and the tissue API follows. Then queue the model pipelines: `az pipelines run --name worker-<model> --branch main` |
| Cluster manifests (resources, env, scaling, a new worker) | Merge the change under `deploy/k8s/` into `main`, then sync Argo CD: the UI, or `argocd app sync aim-inference --core` with a kubeconfig whose namespace is `argocd` |
| Tissue API | Merge into `main` of `aim-inference-tissue-api`. Its pipeline builds, restarts the deployment, checks health and rolls back by itself |
| Gateway | Not in CI. `make images && make k8s-import-images`, then `kubectl -n aim-inference rollout restart deploy/inference-gateway` |
| Roll back a model | Find a good tag: `az acr repository show-tags -n aimlabacr --repository aimlab/aim-inference-worker-<model> --orderby time_desc -o table`. Set `newTag: <sha>` for that image in `overlays/k3s-local/kustomization.yaml`, merge and sync |

### Argo CD and Image Updater

The Application `aim-inference` (`deploy/k8s/argocd/application.yaml`) tracks
this repo at `main`, path `deploy/k8s/overlays/k3s-local`. It ignores
`Deployment.spec.replicas`, because KEDA owns replica counts, and uses
server-side apply. Sync is manual.

Image Updater is installed and the application carries its annotations, but it
does nothing: version 0.17.0 skips the app ("not of supported source type")
because Argo CD 3.x leaves `status.sourceType` empty. Workers still get new
builds because they pull `:main` on every pod start.

### When CI misbehaves

| Symptom | Cause and fix |
|---|---|
| A push to `main` starts no pipeline run | No webhook on the GitHub repo (Settings → Webhooks should list a `dev.azure.com/aimlabdev/…/externalEvents` hook for pushes). Azure DevOps installs it when a pipeline is created from GitHub, or when its triggers are saved: open the pipeline → Edit → Triggers, make sure "Override the YAML continuous integration trigger" is off, and save. For `worker-base`, the push must also touch a watched path |
| Checkout fails with `Authentication failed for dev.azure.com/…/_git/…` | The pipeline points at an old Azure Repos copy. Edit it to use the GitHub repo through `github-extract-areas` |
| `permission denied` on `/var/run/docker.sock` | The agent process is not in the `docker` group (see [Known issues](#6-known-issues)) |
| `docker push` → `authentication required` / `unauthorized` | `DOCKER_CONFIG` was set after `az acr login`. Set and export it first |
| Pipeline green, pods still run old code | The pool was already running: `rollout restart` it |
| Pod `ImagePullBackOff`, `insufficient_scope` | The image repository is missing from scope map `k3s-pull-scope-map` |
| Run waits for permission | A pipeline's first run needs approval for `aim-inference-acr` and pool `k3s-host` on its run page |

## 5. Operations cheat sheet

```bash
# Cluster state
kubectl -n aim-inference get deploy,scaledobject,pods
kubectl -n aim-inference logs deploy/inference-gateway -f
kubectl -n aim-inference logs deploy/worker-pdac --previous   # after a crash
kubectl -n argocd get application aim-inference

# Gateway, from the host (token: GATEWAY_API_TOKEN in deploy/compose.env)
curl -s localhost:30080/healthz
curl -s -H "Authorization: Bearer $GATEWAY_API_TOKEN" localhost:30080/v1/models | jq
curl -s -H "Authorization: Bearer $GATEWAY_API_TOKEN" localhost:30080/v1/queues | jq

# Tissue API
curl -s localhost:30800/health

# Move a worker to the newest :main now
kubectl -n aim-inference rollout restart deploy/worker-pdac

# Batch AI (portal side)
journalctl -u aimviewer-batch-runner -f

# Build agent
pgrep -af Agent.Listener
```

Symptoms and what to check for each are in the
[runbook](MICROSERVICES_ARCHITECTURE.md#runbook).

## 6. Known issues

| Issue | Impact | Suggested fix |
|---|---|---|
| The build agent is a hand-started process | It was started by hand (`sg docker -c './bin/Agent.Listener run'`), so after a reboot nothing builds until it runs again. A user service `azdo-agent` exists (`deploy/azure-devops/install-agent.sh`), but it could not start beside the hand-started agent and its process lacks the `docker` group; it was stopped on 2 Dec 2026 | Reboot at a quiet time so only the service starts, make sure it runs with the `docker` group, then run one pipeline to confirm (`systemctl --user status azdo-agent`) |
| The gateway uses a local `:dev` image | Not reproducible from CI | Give it its own pipeline, like the tissue API, and point the overlay at ACR |
| Image Updater skips the application | The digest each worker runs is not recorded anywhere | Upgrade Image Updater to the 1.x line (supports Argo CD 3.x), or remove it and its annotations |
| Argo CD sync is manual | A manual step after every manifest change | Add `syncPolicy.automated` with prune and self-heal to `application.yaml` |
| `worker-base` default branch in Azure DevOps | It was still `aimviwer2-AI` on 2 Dec 2026, a branch that no longer exists, so a manual run without `--branch main` fails. Pushes to `main` trigger the pipeline normally. `azure-pipelines.yml` also still lists that branch under its triggers (harmless) | Set the pipeline's default branch to `main`; drop the old name from the trigger list with the next change to the pipeline file |
| Leftover Azure DevOps objects | The pipeline `seed-github-model-repos` (id 2) would recreate the old model repos under a personal GitHub account if run. The Azure Repos copies (`model-repo-bootstrap`, the four models, the template) are unused | Delete the pipeline and the Azure Repos copies |
| No fairness between models | A large batch on one model can hold every GPU slot and delay the others | Cap each model below the total, or reserve slots for interactive work with a priority class |
| No Prometheus server | The gateway and workers export metrics, but nothing scrapes them or alerts | Deploy Prometheus and Alertmanager, or Azure Monitor managed Prometheus |
| A GitHub token was pasted into a terminal during the CI setup | Credential exposure | Revoke it on GitHub if that has not been done |
| `inference_platform/broker.py` docstring says KEDA reads group lag | Misleading: the manifests use stream length | Correct the docstring |

The history of this setup is in the git log. The single-service API that
preceded the gateway and workers was removed in December 2026; its files are
in this repo's history up to commit `d9915f9`.
