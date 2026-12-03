#!/usr/bin/env bash
# Build (and optionally push) the images this repo owns: the gateway, the stub
# worker and the shared GPU runtime (worker-base).
#
# Model images and the tissue API are built by their own repos
# (AIMLab-UBC/aim-inference-worker-*, AIMLab-UBC/aim-inference-tissue-api),
# FROM aimlabacr.azurecr.io/aimlab/aim-inference-worker-base:main.
#
#   docker/build.sh                      # build all, tag :dev
#   TARGETS=worker-base TAG=main REGISTRY=aimlabacr.azurecr.io/aimlab docker/build.sh --push
#   TARGETS="gateway worker-stub" docker/build.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REGISTRY="${REGISTRY:-aimlab}"
TAG="${TAG:-dev}"
TARGETS="${TARGETS:-gateway worker-stub worker-base}"
PUSH=0
[[ "${1:-}" == "--push" ]] && PUSH=1

cd "$REPO_DIR"
for target in $TARGETS; do
    image="${REGISTRY}/aim-inference-${target}:${TAG}"
    echo "==> building ${image}"
    DOCKER_BUILDKIT=1 docker build -f docker/Dockerfile --target "$target" -t "$image" \
        --build-arg WORKER_IMAGE="$image" .
    if [[ $PUSH -eq 1 ]]; then
        docker push "$image"
    fi
done
echo "done"
