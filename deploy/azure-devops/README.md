# Azure DevOps bootstrap

Scripts that set up the build side of the platform from nothing: the Azure
DevOps project, the agent pool and its agent on this host, the ACR service
connection and the `worker-base` pipeline. They have been run once for this
host; use them again only to build a new environment.

What the pipelines do day to day, and what to check when one fails, is in
[`docs/CPATHPORTAL_PLATFORM.md`](../../docs/CPATHPORTAL_PLATFORM.md#4-cicd).
The pipeline definition itself is at the repo root:
[`azure-pipelines.yml`](../../azure-pipelines.yml).

## Already provisioned

| Resource | Name |
|---|---|
| Resource group | `rg-aim-inference` (eastus2) |
| Container registry | `aimlabacr` → `aimlabacr.azurecr.io` |
| AcrPush service principal | saved at `~/.config/aimlabacr-push-sp.json` (host only) |
| ACR pull token | `k3s-pull` → `~/.config/aimlabacr-k3s-pull.{username,password}` |
| Azure DevOps organization / project | `https://dev.azure.com/aimlabdev` / `cpathportal` |
| Agent pool | `k3s-host` |

## From scratch

Two steps need the browser:

1. Create a Personal Access Token with: Agent Pools (Read & manage), Build
   (Read & execute), Code (Read), Service Connections (Read, query & manage).
2. In project `cpathportal`, add a **GitHub** service connection named
   `github-extract-areas`, authorised as the GitHub account **AIMLab-UBC**
   (the repos' owner; a collaborator cannot install the push webhook).

Then, signed in with `az login`:

```bash
export AZURE_DEVOPS_EXT_PAT=...
export ADO_ORG=https://dev.azure.com/aimlabdev
# ADO_PROJECT defaults to cpathportal
deploy/azure-devops/bootstrap.sh
```

`bootstrap.sh` creates the project (if needed), the ARM service connection
`aim-inference-acr`, the agent pool `k3s-host` and the pipeline `model-workers`
(renamed `worker-base` in Azure DevOps since). It then runs `install-agent.sh`,
which installs the agent in `~/azdo-agent` with a systemd user service
`azdo-agent`.

The agent's process must be in the `docker` group, or every build fails with
`permission denied` on the Docker socket. On this host the agent that does the
work was started by hand for that reason; see the known issues in
`docs/CPATHPORTAL_PLATFORM.md`.

## Queue a build

```bash
az pipelines run --name worker-base --branch main --org "$ADO_ORG" --project cpathportal
```

The image lands at `aimlabacr.azurecr.io/aimlab/aim-inference-worker-base:<sha>`
and `:main`. Each model repo and the tissue API have their own pipeline
(`worker-<model>`, `tissue-api`).
