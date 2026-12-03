# Kubernetes manifests

What runs on the live host, CI/CD and operations: [`docs/CPATHPORTAL_PLATFORM.md`](../../docs/CPATHPORTAL_PLATFORM.md).

Kustomize layout:

| Path | Purpose |
|------|---------|
| `base/` | Namespace, Redis, gateway (Deployment/Service/HPA/PDB), tissue-api, one Deployment + KEDA `ScaledObject` per model, shared config |
| `overlays/prod-gpu/` | GPU node pool selectors, NFS volumes, registry image tags, higher scaling ceilings |
| `overlays/k3s-local/` | The current single-node k3s host: hostPath volumes, HF cache, NodePort gateway (30080) and tissue-api (30800). Model workers pull from Azure Container Registry. |
| `overlays/dev-cpu/` | No GPUs: gateway + Redis + stub worker for smoke tests |
| `addons/` | Pinned KEDA and NVIDIA device plugin manifests (cluster-admin) |
| `argocd/` | Argo CD install script and the Application that syncs `overlays/k3s-local` |

## Local k3s, step by step (manual)

```bash
make images                                   # build images with Docker
make k8s-addons                               # KEDA + device plugin (once; cluster-admin)
make k8s-import-images                        # docker save | k3s ctr images import (the gateway; workers come from ACR)
deploy/k8s/overlays/k3s-local/create-secret.sh  # namespace + Secret from deploy/compose.env (kustomize never manages the Secret)
deploy/k8s/overlays/k3s-local/create-acr-pull-secret.sh  # ACR pull secret for workers
make k8s-apply-local                          # kubectl apply -k overlays/k3s-local
kubectl -n aim-inference get deploy,scaledobject,pods
curl -H "Authorization: Bearer $GATEWAY_API_TOKEN" http://127.0.0.1:30080/v1/models
```

Stop the compose stack first (`make compose-down`): both would claim the GPUs.

## Building this host's setup from scratch

Day-to-day shipping (which push builds what, how to sync, how to roll back) is
in [`docs/CPATHPORTAL_PLATFORM.md`](../../docs/CPATHPORTAL_PLATFORM.md#4-cicd).
The steps below are the one-time setup behind it.

1. **Azure resources:** resource group `rg-aim-inference` (eastus2) and
   registry `aimlabacr`; an AcrPush service principal
   (`~/.config/aimlabacr-push-sp.json`) and a pull token
   (`~/.config/aimlabacr-k3s-pull.{username,password}`).

   The pull token's scope map, `k3s-pull-scope-map`, lists each repository it
   may read. **Add every new image repository to it**, or pods fail with
   `insufficient_scope: authorization failed`:

   ```bash
   az acr scope-map update -r aimlabacr -n k3s-pull-scope-map \
     --add-repository aimlab/<repo> content/read
   ```

2. **Azure DevOps** (organization `aimlabdev`, project `cpathportal`): the
   agent pool, service connections, agent and `worker-base` pipeline. See
   [`deploy/azure-devops/README.md`](../azure-devops/README.md).

3. **Cluster add-ons, secrets and workloads:** the block under
   [Local k3s, step by step](#local-k3s-step-by-step-manual).

4. **Argo CD:**

   ```bash
   deploy/k8s/argocd/install.sh
   ```

   It installs Argo CD and Image Updater and creates the Application
   `aim-inference`, which tracks `main` of this repo at
   `deploy/k8s/overlays/k3s-local`. Sync is manual: use the UI, or

   ```bash
   KUBECONFIG=<a kubeconfig whose namespace is argocd> argocd app sync aim-inference --core
   ```

   To let Argo CD apply every merged change by itself:

   ```bash
   kubectl -n argocd patch app aim-inference --type merge -p '{
     "spec":{"syncPolicy":{"automated":{"prune":false,"selfHeal":true},
       "syncOptions":["CreateNamespace=true","ServerSideApply=true"]}}}'
   ```

## Pin or roll back a worker

Edit the `images:` block in
[`overlays/k3s-local/kustomization.yaml`](overlays/k3s-local/kustomization.yaml),
set `newTag` to an earlier short sha that exists in ACR, merge it into `main`
and sync the application.

```bash
az acr repository show-tags -n aimlabacr --repository aimlab/aim-inference-worker-pdac -o table
```

## Secrets Argo CD must not own

- `inference-secrets` (`GATEWAY_API_TOKEN`, `HF_TOKEN`): only [`overlays/k3s-local/create-secret.sh`](overlays/k3s-local/create-secret.sh)
- `acr-pull`: only [`overlays/k3s-local/create-acr-pull-secret.sh`](overlays/k3s-local/create-acr-pull-secret.sh)

Neither is part of a kustomization, so a sync cannot change or delete them.

## Any other cluster

```bash
kubectl kustomize deploy/k8s/overlays/prod-gpu | less      # inspect
kubectl apply -k deploy/k8s/overlays/prod-gpu
```

Prerequisites: the NVIDIA device plugin (so pods can request
`nvidia.com/gpu`) and KEDA (`ScaledObject`); both are in `addons/`.
