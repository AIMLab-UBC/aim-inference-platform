# Adding a new AI model to cPathPortal

**From an empty GitHub repo to a model users can run in the viewer and in Batch AI**  ·  **Updated:** 3 Dec 2026  ·  Deployment and CI/CD: [`CPATHPORTAL_PLATFORM.md`](CPATHPORTAL_PLATFORM.md)

> This page walks through every step, in order, with the commands used on the live host. The running example is a model called **`tumor_grader`**. Replace it with your model's name everywhere. Secrets are never written here; [`CPATHPORTAL_PLATFORM.md`](CPATHPORTAL_PLATFORM.md) says where each one lives.

---

## Contents

1. [What you will touch](#what-you-will-touch)
2. [Before you start](#before-you-start)
3. [Step 1 — Create the model repo](#step-1--create-the-model-repo)
4. [Step 2 — Write the model](#step-2--write-the-model)
5. [Step 3 — Test it on the host](#step-3--test-it-on-the-host)
6. [Step 4 — Build pipeline in Azure DevOps](#step-4--build-pipeline-in-azure-devops)
7. [Step 5 — Let the cluster pull the image](#step-5--let-the-cluster-pull-the-image)
8. [Step 6 — Put the weights on the host](#step-6--put-the-weights-on-the-host)
9. [Step 7 — Declare the worker in aim-inference-platform](#step-7--declare-the-worker-in-aim-inference-platform)
10. [Step 8 — Deploy](#step-8--deploy)
11. [Step 9 — Portal side (AIMViewer)](#step-9--portal-side-aimviewer)
12. [Step 10 — Check it end to end](#step-10--check-it-end-to-end)
13. [Shipping updates later](#shipping-updates-later)
14. [Disabling or removing a model](#disabling-or-removing-a-model)
15. [Troubleshooting](#troubleshooting)
16. [Names cheat sheet](#names-cheat-sheet)

---

## What you will touch

A model is its own container image that runs as a **worker**. The worker takes regions from its own Redis stream, and KEDA scales it from zero when work arrives. The gateway, the queue, the slide reading and the overlay handling already exist. A new model adds only its own code and a few declarations.

```
 GitHub repo aim-inference-worker-tumor-grader         (your code: models/tumor_grader_model.py)
        │ push main
        ▼
 Azure DevOps pipeline worker-tumor-grader             (agent pool k3s-host, on this VM)
        │ docker build FROM worker-base:main
        ▼
 ACR aimlabacr.azurecr.io/aimlab/aim-inference-worker-tumor-grader:main
        │ pulled by the cluster with token acr-pull   ◄── scope map k3s-pull-scope-map must list the repo
        ▼
 k3s namespace aim-inference: Deployment worker-tumor-grader + KEDA ScaledObject
        ▲   declared in aim-inference-platform deploy/k8s/…, applied by Argo CD app aim-inference (manual sync)
        │
 gateway /v1/models  ◄── models.tumor_grader in config.container.json
        │
 AIMViewer viewer panel and Batch AI  ◄── grant model.tumor_grader (on by default)
```

| Where | What you add | Who can do it |
|---|---|---|
| GitHub | New repo `aim-inference-worker-<name>` from the template | The owner of the `AIMLab-UBC` GitHub account (collaborators cannot create repos there) |
| Model repo | `models/<name>_model.py`, `requirements.txt`, pipeline `ModelName` | Model developer |
| Azure DevOps `aimlabdev/cpathportal` | Pipeline `worker-<name>` | Project admin |
| ACR `aimlabacr` | Repository added to scope map `k3s-pull-scope-map` | Azure contributor on the registry |
| Host `/data/models` | Weights | `ubuntu` on the VM |
| `aim-inference-platform` (branch `main`) | Worker manifest, config entry, overlay entries | Platform developer |
| Argo CD | Sync app `aim-inference` | Platform developer |
| `aimviewer` | Display name (optional) | Portal developer |

---

## Before you start

- [ ] **GitHub access.** The new repo must be created under `AIMLab-UBC` by the account owner; you need write access to it. The Azure DevOps GitHub service connection `github-extract-areas` must be able to read the new repo; if it uses a fine-grained token, add the repo to that token's repository list.
- [ ] **Azure DevOps.** You can create pipelines in org `aimlabdev`, project `cpathportal`. No Azure account is signed in on the host: run `az login`, `az extension add --name azure-devops` and `az devops configure -d organization=https://dev.azure.com/aimlabdev project=cpathportal` first.
- [ ] **Azure.** Your `az login` account can update the `aimlabacr` registry.
- [ ] **Cluster.** `kubectl` on the host reaches k3s (`kubectl -n aim-inference get pods`) and you can reach the Argo CD UI or CLI.
- [ ] **Know your model's needs.** GPU memory at your batch size, input scale (µm per pixel), weight files, and whether it downloads anything from Hugging Face.

**The GPU budget is the hard limit.** The host has 4 × T4 (16 GB each), and each T4 is split into two scheduling slots, so two pods can share a card. Every worker process is capped at **`GPU_MEMORY_FRACTION = 0.45`** of its card, about **7 GB** (configmap `inference-env`, see `inference_platform/gpu.py`). Your model, at its batch size, must fit in that. Use a **fixed batch size**; probing for the largest batch that fits misjudges free memory when the neighbour on the card grows later.

---

## Step 1 — Create the model repo

**Name it** `aim-inference-worker-<name-with-dashes>`. The model id itself is **snake_case** (`tumor_grader`). Both names appear in many places, so pick them once (see the [cheat sheet](#names-cheat-sheet)).

**Option A, GitHub UI.** Open `AIMLab-UBC/aim-inference-worker-template`, choose **Use this template → Create a new repository**, private, name `aim-inference-worker-tumor-grader`. Clone it to `~/code/aim-inference-workers/`.

**Option B, from the host.** Ask the account owner to create an empty private repo `AIMLab-UBC/aim-inference-worker-tumor-grader`, then copy the local template and push it:

```bash
cd ~/code/aim-inference-workers
cp -r aim-inference-worker-template aim-inference-worker-tumor-grader
cd aim-inference-worker-tumor-grader && rm -rf .git && git init -b main && git add -A && git commit -m "Start from template"
git remote add origin git@github.com:AIMLab-UBC/aim-inference-worker-tumor-grader.git
git push -u origin main
```

The repo holds only your model:

| File | Purpose |
|---|---|
| `models/MODEL_NAME_model.py` | Rename to `models/tumor_grader_model.py`. The class, `build_model()` and the hyperparameter schema |
| `requirements.txt` | Pip packages **beyond** the base image. Pin versions |
| `Dockerfile` | `FROM aimlab/aim-inference-worker-base:main`, installs requirements, copies `models/` (add `COPY module/ /app/module/` if you keep helper code in `module/`, as PDAC does) |
| `azure-pipelines.yml` | Builds and pushes the image on every push to `main` |

**Do not copy platform code** (worker loop, Redis, slide reading) into the repo. It lives in the base image, built from `aim-inference-platform`, so every model gets fixes to it.

---

## Step 2 — Write the model

Fill in the three TODOs in `models/tumor_grader_model.py`. The template is a working example that draws positive tiles; keep its shape.

### The contract

```python
class TumorGraderModel(BaseAIModel):            # from models.base_model (in the base image)
    def __init__(self):
        super().__init__(model_name="tumor_grader", model_version="0.1.0")
        self.description = "One sentence shown under the model in the panel."
        self.requires_mask = True
        self.accepts_mpp = True                 # True if patch size / thresholds depend on µm per pixel
        self.hyperparameters = {...}            # defaults

    def initialize(self, config): ...           # load weights once per worker process
    def process(self, image, mask=None, annotation_points=None, hyperparameters=None) -> dict: ...
    def get_hyperparameters_schema(self) -> dict: ...
    def cleanup(self): ...

def build_model(section: dict, device: str) -> BaseAIModel:
    """The worker calls this. section = config.json models.tumor_grader."""
```

The worker finds the model by name: it imports `models.<MODEL_NAME>_model` and calls `build_model(section, device)`. No change to the platform's loader is needed.

### What `process()` gets

- `image`: the region already cut from the slide, RGB, at the downsample the user chose.
- `mask`: the annotation polygon as a binary image of the same size.
- `hyperparameters`: the user's settings merged over your defaults. If `accepts_mpp` is true it also holds `mpp` (µm per pixel of the image you were given) and `downsample`.

### What `process()` returns

```python
return {
    "success": True,
    "processed_image": overlay,          # PIL image the size of the input; RGBA with transparency
    "scores": {...},                     # numbers; see "Batch AI summaries" below
    "str_result": "Grade 2 (71%)",       # one line shown in the panel and in batch results
    "metadata": {...},                   # anything else worth keeping
}
# on a region you cannot handle:
return {"success": False, "error": "No tissue inside the annotation."}
```

Raising an exception also fails just that region, with the exception text. The worker clears the GPU cache and carries on.

### Progress and cancel

Call `report_progress(patch_done=i, patch_total=n, progress_percent=…, progress_stage="inference", progress_label=f"Tiles {i} / {n}")` (from `progress_report`) inside your batch loop. It drives the progress bar, and it is also where a user's **cancel** stops the task, so call it at least every few seconds.

### Hyperparameter schema

`get_hyperparameters_schema()` decides what the panel and the New batch dialog render. Types: `int`, `float`, `bool`, `string`, `choice`.

```python
"threshold": {"type": "float", "default": 0.5, "min": 0.0, "max": 1.0,
              "description": "Score above which a tile counts as positive"},
```

### Batch AI summaries

Batch AI adds up each region's `scores` into a per-slide and per-patient result (`aimviewer/services/batch.py`). It understands these keys; use them where they fit and your model gets slide and patient summaries for free:

| Kind | Keys | How they combine |
|---|---|---|
| Counts | `num_pos`, `num_neg`, `num_total`, `total_nuclei`, `n_tissue_patches`, `n_tumor_patches`, `n_mil_patches`, `tumor_patches_found`, `total_processed_patches` | Summed. `num_pos`/`num_total` also give a percent positive |
| Class probabilities | `prob_<class>` or `<class>_probability` | Averaged, weighted by `n_tumor_patches` (or `tumor_patches_found`); the top class becomes the slide's or patient's **call** |
| Cell types | `nuclei_by_type` (dict), `mean_nucleus_area` | Summed per type; area averaged by nucleus count |

Other keys are kept per region but not summarised. Class names show as written; to give them a nicer label add them to `CLASS_LABELS` in `aimviewer/services/batch.py`.

### Paths and settings

Put weight paths and model settings in the model's **config section** (step 7), not in code. Inside the container, `/data/models` on the host is mounted read-only at `/models`. `build_model()` receives that section; the template passes `weights_path` and every other key through to `initialize()`.

---

## Step 3 — Test it on the host

Build the image exactly as CI will, then load the model and run it once on a real region before any cluster work.

```bash
cd ~/code/aim-inference-workers/aim-inference-worker-tumor-grader
export DOCKER_CONFIG=$HOME/.docker-tg && mkdir -p $DOCKER_CONFIG   # private config avoids buildx lock errors
az acr login --name aimlabacr
docker build --pull -t tg:dev --build-arg MODEL_NAME=tumor_grader .
```

Load the model and run one region, on a spare GPU slot (check `nvidia-smi` first), with the weights mounted where the cluster mounts them:

```bash
docker run --rm -i --gpus '"device=3"' --user $(id -u) -w /app \
  -v /data/models:/models:ro -v /data/omero/data:/slides:ro -v "$PWD/tests":/tests:ro \
  --entrypoint python tg:dev - <<'PY'
from PIL import Image
from models.tumor_grader_model import build_model
m = build_model({"weights_path": "/models/tumor_grader/weights.pth"}, "cuda")
img = Image.open("/tests/region.png").convert("RGB")       # a region you saved from a slide
out = m.process(img, Image.new("L", img.size, 255), hyperparameters={})
print(out["success"], out.get("str_result"), out.get("scores"))
out["processed_image"].save("/tmp/overlay.png")
PY
```

Watch `nvidia-smi` while it runs: peak memory must stay under about **7 GB**.

Add **unit tests** under `tests/` that need no GPU and no weights (synthetic images, a tiny network or a stub). `aim-inference-tissue-api` shows the pattern: its pipeline runs them inside the freshly built image before pushing.

---

## Step 4 — Build pipeline in Azure DevOps

**Edit `azure-pipelines.yml` first:**

- Set the `ModelName` parameter's **default** to `tumor_grader`. Runs triggered by a push always use the default.
- The image name is `aim-inference-worker-${{ parameters.ModelName }}`, which gives `…-worker-tumor_grader`. If you want the repo-style dash name (as the other models use), replace `IMAGE_NAME` with the literal `aim-inference-worker-tumor-grader`. Whatever you choose, use the same name in steps 5 and 7.
- Make sure `DOCKER_CONFIG` is set **before** `az acr login`. The template had them the other way round until 19 Nov 2026 (fixed in the local template, commit `ed510b3`; PDAC fixed it in `268a961`). In the wrong order, `docker push` fails with `unauthorized`.

**Create the pipeline** (once), from the host:

```bash
az pipelines create --name worker-tumor-grader \
  --repository AIMLab-UBC/aim-inference-worker-tumor-grader --repository-type github \
  --branch main --yml-path azure-pipelines.yml \
  --service-connection <id>     # id of github-extract-areas: az devops service-endpoint list --query "[?name=='github-extract-areas'].id" -o tsv
```

or in the UI: **Pipelines → New pipeline → GitHub → the repo → Existing YAML → `/azure-pipelines.yml`**.

**First run.** Azure DevOps asks to authorise the pipeline for the service connection `aim-inference-acr` and the agent pool `k3s-host`; approve both on the run page. The run should end with `Pushed …:<sha> and …:main`. Check:

```bash
az acr repository show-tags -n aimlabacr --repository aimlab/aim-inference-worker-tumor-grader -o table
```

From now on every push to `main` builds and pushes `:<sha12>` and `:main`.

---

## Step 5 — Let the cluster pull the image

The cluster pulls from ACR with a token that can read **only the repositories listed in its scope map**. Add the new one:

```bash
az acr scope-map update -r aimlabacr -n k3s-pull-scope-map \
  --add-repository aimlab/aim-inference-worker-tumor-grader content/read
```

Skip this and pods fail with `ImagePullBackOff` and `insufficient_scope: authorization failed`.

---

## Step 6 — Put the weights on the host

```bash
sudo mkdir -p /data/models/tumor_grader
sudo cp weights.pth /data/models/tumor_grader/
sudo chmod -R a+rX /data/models/tumor_grader        # workers run as uid 10001
```

The pod sees this as `/models/tumor_grader/weights.pth`. Weights stay out of the image so images stay small and weights can change without a build.

**Hugging Face downloads** (a foundation-model encoder, for example): workers get `HF_TOKEN` from Secret `inference-secrets`, but the persistent cache `/data/models/hf-cache` is mounted only into deployments listed in the overlay's `hf-cache.yaml` patch (today `pdac` and `sam3`). Add your model there (step 7), or every cold start downloads the weights again.

---

## Step 7 — Declare the worker in aim-inference-platform

Work on a branch of `main`, in a worktree so the main checkout stays clean:

```bash
cd ~/code/aim-inference-platform
git worktree add ~/code/aim-inference-platform-tumor-grader -b add-tumor-grader origin/main
cd ~/code/aim-inference-platform-tumor-grader
python scripts/new_model.py tumor_grader --min 0 --max 4 --weights models/tumor_grader/weights.pth
```

**Pass `--min 0`**; the script's default is 1, which keeps a GPU busy around the clock. The script writes:

| File | What it adds |
|---|---|
| `deploy/k8s/base/workers/worker-tumor-grader.yaml` | Deployment (1 GPU slot, probes on `/readyz` and `/healthz`, slides and weights read-only) and KEDA ScaledObject on stream `inference:tasks:tumor_grader` |
| `deploy/k8s/base/kustomization.yaml` | Lists the new file |
| `config.json`, `deploy/k8s/base/config.container.json` | `models.tumor_grader` with `weights_path` |

**Then edit by hand:**

1. **Image name.** The script writes `image:` and the `WORKER_IMAGE` env as `aimlab/aim-inference-worker-tumor-grader:dev` (the model id with dashes). That is the key the overlay rewrites below; if your ACR image has a different name (EC's is `…-worker-ec`), change both.
2. **Model config** in `deploy/k8s/base/config.container.json`. This is what the worker reads **and** what the gateway lists:
   ```json
   "tumor_grader": {
     "enabled": true,
     "pool": "general",
     "scale_to_zero": true,
     "description": "Tumour grade from H&E regions",
     "weights_path": "/models/tumor_grader/weights.pth",
     "device": "auto",
     "batch_size": 16
   }
   ```
3. **Overlay** `deploy/k8s/overlays/k3s-local/kustomization.yaml`:
   - under `images:` add
     ```yaml
     - name: aimlab/aim-inference-worker-tumor-grader
       newName: aimlabacr.azurecr.io/aimlab/aim-inference-worker-tumor-grader
       newTag: main
     ```
   - add `tumor_grader` to the label list of the **ACR pull** patch: `aim.inference/model in (pdac, hovernet, ec_cancer, deepliif, sam3, tumor_grader)`. This gives the pod the `acr-pull` secret and `imagePullPolicy: Always`. Without it the pod can't pull, and with a cached `:main` it would never pick up a new build;
   - if it uses Hugging Face, add it to the `hf-cache.yaml` selector too.
   The host-path volumes and the `nvidia` runtime class are applied to every model deployment automatically.
4. **Resources and timing** in the worker YAML. Requests `nvidia.com/gpu: 1` (one slot, half a card). Raise the memory limit if the model needs more than 12 Gi of RAM. `cooldownPeriod` is how long an idle pool stays up before scaling to zero (600 s; PDAC uses 900 s). `terminationGracePeriodSeconds: 1800` lets a running region finish on shutdown.
5. *(Optional)* add the image to the Image Updater `image-list` annotation in `deploy/k8s/argocd/application.yaml`, like the others. Image Updater does not currently roll anything out (see [Shipping updates](#shipping-updates-later)), so this is for consistency only.

**Check the result** before pushing:

```bash
kubectl kustomize deploy/k8s/overlays/k3s-local | grep -n -A3 'worker-tumor-grader' | head -40
kubectl apply -k deploy/k8s/overlays/k3s-local --dry-run=server | grep tumor
python -m pytest tests -q            # platform tests; no GPU needed
```

Commit, push the branch (`git push -u origin add-tumor-grader`) and open a pull request into `main`; changes reach `main` only through pull requests. A change limited to `deploy/` and `config.json` does not start the `worker-base` pipeline.

---

## Step 8 — Deploy

1. **Sync Argo CD.** App `aim-inference` tracks `aim-inference-platform@main`, path `deploy/k8s/overlays/k3s-local`, and syncs **only by hand**: `argocd app sync aim-inference`, or **Sync** in the UI. Look at the diff first: it should add the Deployment and ScaledObject and change the `inference-config` ConfigMap.
2. **Restart the gateway.** The gateway reads its model catalogue once at start, and the ConfigMap has no hash suffix, so a sync alone does not restart it:
   ```bash
   kubectl -n aim-inference rollout restart deploy/inference-gateway
   kubectl -n aim-inference rollout status deploy/inference-gateway
   ```
3. **Expect zero pods.** The worker sits at 0 replicas until the first job.

```bash
kubectl -n aim-inference get deploy/worker-tumor-grader scaledobject/worker-tumor-grader
TOKEN=$(kubectl -n aim-inference get secret inference-secrets -o jsonpath='{.data.GATEWAY_API_TOKEN}' | base64 -d)
curl -s -H "Authorization: Bearer $TOKEN" localhost:30080/v1/models | python3 -m json.tool | grep -A12 '"tumor_grader"'
```

The model should be listed with `"available": true`, `"in_catalog": true` and `"replicas": 0`.

---

## Step 9 — Portal side (AIMViewer)

**Nothing is required.** The viewer's AI panel and Batch AI's model picker list whatever the gateway serves.

- **Access.** Each model is a grant `model.<name>`, **on by default** for every group that has AI at all (`panel.ai_process`; Batch AI also needs the portal's AI access). To restrict a model, root switches `model.tumor_grader` off for a group under **Access grants** in the portal.
- **Settings before the first run.** The settings form comes from the descriptor the worker publishes when it starts. Until a `tumor_grader` worker has run once, the panel lists the model but has no settings to show, so jobs use your defaults. After the first job the form appears and stays (the descriptor is kept in Redis).
- **Display name** *(optional, cosmetic).* Unknown models show their raw id. For a nicer name, add `"tumor_grader": "Tumour grader"` to the label maps in:
  - `aimviewer/features.py` (`MODEL_LABELS`: viewer and access grants)
  - `aimviewer/services/notifications.py` (`MODEL_LABELS`: emails)
  - `frontend/dataset-manager/src/utils/params.ts` (`modelLabel`: portal)

  Deploy with the usual flow: branch → merge into `aimviewer2-agentic` → `~/deploy.sh`.

---

## Step 10 — Check it end to end

1. **Viewer.** Open a slide, draw a small region, open the AI panel, choose the model and run it. The panel shows "scale to zero" and a capacity line; the first run waits for a cold start.
2. **Watch it scale and load:**
   ```bash
   kubectl -n aim-inference get pods -l app.kubernetes.io/name=worker-tumor-grader -w
   kubectl -n aim-inference logs -f deploy/worker-tumor-grader
   ```
   A pod should appear within about 10 s of the job (KEDA polls every 10 s), pull the image, load the weights (`model tumor_grader loaded in …s`) and become Ready.
3. **Result.** The overlay appears on the slide and the panel shows `str_result`.
4. **Batch AI.** In the portal, select two or three slides → **Run AI on selected** → the model. Check that slide and patient results and the CSV make sense ([Batch AI summaries](#batch-ai-summaries)).
5. **Scale down.** About `cooldownPeriod` after the last region, the pod goes away.
6. **GPU sharing.** Run it while another model is busy and watch `nvidia-smi`: no `CUDA out of memory` in either pod's log.

Then add the model to the tables in [`CPATHPORTAL_PLATFORM.md`](CPATHPORTAL_PLATFORM.md) (components, repositories, pipelines).

---

## Shipping updates later

| Change | What to do |
|---|---|
| Model code or requirements | Push to `main` of the model repo. The pipeline pushes a new `:main`. Pods pull `:main` on every start, so the **next scale-up** runs it. To switch a pool that is running now: `kubectl -n aim-inference rollout restart deploy/worker-tumor-grader` |
| Weights | Replace the files under `/data/models/tumor_grader`, then restart the deployment as above (running pods keep the old weights in memory) |
| Settings in `config.container.json`, replicas, cooldown, resources | Change them in `aim-inference-platform` through a pull request into `main`, then sync Argo CD. Restart the gateway if you changed `description`, `pool`, `enabled` or `scale_to_zero` |
| The shared worker runtime | Merge the change into `main` of `aim-inference-platform`; pipeline `worker-base` rebuilds the base image. Then re-run the model pipelines (`az pipelines run --name worker-tumor-grader`) so each image picks it up |
| Roll back a bad build | Find a good tag: `az acr repository show-tags -n aimlabacr --repository aimlab/aim-inference-worker-tumor-grader --orderby time_desc -o table`. Either pin `newTag: <sha>` in the overlay and sync, or re-tag that build as `:main` (`docker pull …:<sha> && docker tag … :main && docker push …:main`) and restart the deployment |

Argo CD Image Updater is installed and annotated, but it does not roll workers out today. New builds reach pods through `:main` with `imagePullPolicy: Always`.

---

## Disabling or removing a model

- **Hide it from users** without touching the cluster: switch off `model.<name>` per group under **Access grants**.
- **Disable it:** set `"enabled": false` in `config.container.json`, sync, restart the gateway. The gateway stops accepting jobs for it; the worker manifest can stay.
- **Remove it:** delete the worker YAML and its line in `deploy/k8s/base/kustomization.yaml`, the config entry and the overlay entries; sync (Argo CD prunes the Deployment and ScaledObject); restart the gateway. Then disable the pipeline, and if you like, remove the repo from the scope map and delete it from ACR. Past AI runs and overlays in the portal are kept.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Pipeline: `docker push` → `unauthorized` | `DOCKER_CONFIG` set after `az acr login`. Set it first ([step 4](#step-4--build-pipeline-in-azure-devops)) |
| Pipeline waits for permission | First run needs approval for `aim-inference-acr` and pool `k3s-host` on the run page |
| Pipeline can't check out the repo | The GitHub connection's token or app can't see the new repo; add the repo to it |
| Pod `ImagePullBackOff`, `insufficient_scope` | Repo missing from scope map `k3s-pull-scope-map` ([step 5](#step-5--let-the-cluster-pull-the-image)) |
| Pod `ImagePullBackOff`, `not found` / `pull access denied` for `aimlab/…:dev` | The overlay's `images:` entry is missing, or its `name:` doesn't match `image:` in the worker YAML; or the model isn't in the ACR-pull patch's label list |
| Gateway: `404` unknown model | Not in `config.container.json`, `enabled` false, or the gateway wasn't restarted after the sync |
| Job queued, no pod ever appears | `kubectl -n aim-inference describe scaledobject worker-tumor-grader`: the stream name must be `inference:tasks:<model id>` (snake_case, as in `MODEL_NAME`) |
| Pod `Pending` | Every GPU slot is taken (8 on this host). It starts when another pool scales down. `kubectl describe pod` shows `Insufficient nvidia.com/gpu` |
| Startup probe fails, pod restarts | Weights missing or unreadable (`chmod a+rX`), wrong path in config, or loading takes longer than 15 min (startup probe allows 90 × 10 s) |
| `unknown model 'x': no loader branch and no models/x_model.py` | File name must be `models/<MODEL_NAME>_model.py`, and `MODEL_NAME` in the image and the Deployment must match the config key |
| `CUDA out of memory` | Model over its ~7 GB share. Lower `batch_size` in the config section; don't use automatic batch sizing |
| Region fails "outside the permitted roots" | Slides must be under `/data/omero/data` (mounted as `/slides`). In-place Transfer imports that are symlinks to `transfer_staging` don't resolve inside pods |
| Panel shows the model but no settings | No worker has started yet to publish the descriptor; run one job |
| Batch results show only a region count | `scores` keys aren't ones Batch AI summarises ([table](#batch-ai-summaries)) |

Logs: `kubectl -n aim-inference logs deploy/worker-tumor-grader` (worker), `… deploy/inference-gateway` (gateway), `journalctl -u aimviewer-batch-runner` (batches). Metrics: workers serve Prometheus on port 9100 (`/metrics`).

---

## Names cheat sheet

| Thing | Example | Rule |
|---|---|---|
| Model id | `tumor_grader` | snake_case. Used in `MODEL_NAME`, the config key, the stream, the grant |
| Model file | `models/tumor_grader_model.py` | `<model id>_model.py` |
| Repo | `aim-inference-worker-tumor-grader` | dashes |
| ADO pipeline | `worker-tumor-grader` | |
| Image | `aimlabacr.azurecr.io/aimlab/aim-inference-worker-tumor-grader:main` | Same name in the pipeline, the scope map and the overlay |
| Manifest image key | `aimlab/aim-inference-worker-tumor-grader:dev` | Rewritten by the overlay's `images:` |
| Deployment / ScaledObject | `worker-tumor-grader` | |
| Label | `aim.inference/model: tumor_grader` | Model id. Overlay patches select on it |
| Redis stream | `inference:tasks:tumor_grader` | Model id |
| Config section | `models.tumor_grader` in `deploy/k8s/base/config.container.json` | Model id |
| Weights on host / in pod | `/data/models/tumor_grader/` → `/models/tumor_grader/` | |
| Portal grant | `model.tumor_grader` | On by default |

Existing models for reference: `pdac` (repo `…-worker-pdac`, Hugging Face encoder, heavy pool), `ec_cancer` (image `…-worker-ec`), `deepliif`, `hovernet`.

**Further reading:** in `aim-inference-platform`: `deploy/k8s/README.md` (cluster), `docs/MICROSERVICES_ARCHITECTURE.md` (design), `docs/CPATHPORTAL_PLATFORM.md` (CI/CD), `worker/templates/model_template.py` (annotated template), `tests/test_template.py` (template model run through the worker loop). The service connection keeps its original name, `github-extract-areas`.
