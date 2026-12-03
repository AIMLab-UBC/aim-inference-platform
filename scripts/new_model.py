#!/usr/bin/env python3
"""Add the platform-side pieces for a new region-processing model worker.

    python scripts/new_model.py my_model --pool general --min 0 --max 4

The model itself lives in its own repo:
  1. Create AIMLab-UBC/aim-inference-worker-<name> from
     aim-inference-worker-template and implement models/<name>_model.py +
     requirements.txt there (its Dockerfile builds FROM worker-base:main).
  2. Run this script here to add the k8s Deployment and the config section.
  3. Register the Azure Pipeline worker-<name> (yml is in the template) and
     add Image Updater annotations on the Argo CD Application.

Creates / updates:
  deploy/k8s/base/workers/worker-<name>.yaml  Deployment + ScaledObject
  deploy/k8s/base/kustomization.yaml          lists the new file
  config.json, deploy/k8s/base/config.container.json
                                              models.<name> sections (weights_path)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def render(template: str, **values: str) -> str:
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="snake_case model id, e.g. tumor_grader")
    parser.add_argument("--pool", default="general")
    parser.add_argument("--min", type=int, default=1, help="min replicas (0 = scale to zero)")
    parser.add_argument("--max", type=int, default=4)
    parser.add_argument("--weights", default=None, help="weights path for config.json (default models/<name>/weights.pth)")
    args = parser.parse_args()

    name = args.name
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        print("name must be snake_case: lowercase letters, digits, underscores", file=sys.stderr)
        return 2
    dash = name.replace("_", "-")
    values = dict(name=name, dash=dash, min=str(args.min), max=str(args.max))
    created: list[str] = []

    # 1. k8s manifest + kustomization
    manifest = ROOT / "deploy/k8s/base/workers" / f"worker-{dash}.yaml"
    if not manifest.exists():
        manifest.write_text(render((ROOT / "worker/templates/worker.k8s.yaml").read_text(), **values))
        created.append(str(manifest))
    kust = ROOT / "deploy/k8s/base/kustomization.yaml"
    text = kust.read_text()
    entry = f"  - workers/worker-{dash}.yaml\n"
    if entry not in text:
        text = text.replace("configMapGenerator:", entry + "configMapGenerator:", 1)
        kust.write_text(text)
        created.append(f"{kust} (+{entry.strip()})")

    # 2. config sections
    weights_local = args.weights or f"models/{name}/weights.pth"
    weights_container = "/models/" + weights_local.split("models/", 1)[-1] if "models/" in weights_local else weights_local
    for cfg_path, weights in ((ROOT / "config.json", weights_local),
                              (ROOT / "deploy/k8s/base/config.container.json", weights_container)):
        cfg = json.loads(cfg_path.read_text())
        models = cfg.setdefault("models", {})
        if name not in models:
            models[name] = {
                "enabled": True,
                "pool": args.pool,
                "scale_to_zero": args.min == 0,
                "weights_path": weights,
                "device": "auto",
            }
            cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
            created.append(f"{cfg_path} (+models.{name})")

    print("Created / updated:")
    for item in created:
        print("  ", item)
    print(f"""
Next steps
  1. Create AIMLab-UBC/aim-inference-worker-{dash} from aim-inference-worker-template;
     implement models/{name}_model.py and requirements.txt there
  2. Put weights at {weights_local} on the k3s host (mounted as {weights_container})
  3. Create Azure Pipeline worker-{dash} from that repo's azure-pipelines.yml
  4. Add the Image Updater image-list entry for aim-inference-worker-{dash}
  5. Push this repo (Argo CD applies the Deployment) and the model repo (CI builds the image)
""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
