"""Step 1: check which c-CRAB Stage-4 instances have a pullable prebuilt image.

Queries ghcr.io anonymously for each instance's manifest (no pull, no Docker) and
records the compressed image size. Usage:

    .venv/bin/python validation/check_images.py <c-CRAB clone>/results_pipeline_funnel/stage4_agent_resolved.jsonl \
        > validation/results/step1_image_manifest.jsonl
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REGISTRY = "ghcr.io"
ORG = "c-crab-benchmark"
ACCEPT = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
])


def slug(instance_id: str) -> str:
    # Mirrors c-CRAB execution/container_runtime.get_docker_image_name, minus the
    # local "reviewbench/" prefix the harness retags to.
    return instance_id.split("@")[0].lower()


def _get(url: str, token: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers={"Accept": ACCEPT})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {}


def check(instance_id: str) -> dict:
    repo = f"{ORG}/{slug(instance_id)}"
    out = {"instance_id": instance_id, "image": f"{REGISTRY}/{repo}:latest",
           "local_tag": f"reviewbench/{slug(instance_id)}"}
    _, tok = _get(f"https://{REGISTRY}/token?scope=repository:{repo}:pull")
    status, manifest = _get(f"https://{REGISTRY}/v2/{repo}/manifests/latest", tok.get("token"))
    out["status"] = status
    if status == 200:
        layers = manifest.get("layers")
        if layers is None and manifest.get("manifests"):  # multi-arch index
            amd = next((m for m in manifest["manifests"]
                        if m.get("platform", {}).get("architecture") == "amd64"), manifest["manifests"][0])
            _, sub = _get(f"https://{REGISTRY}/v2/{repo}/manifests/{amd['digest']}", tok.get("token"))
            layers = sub.get("layers", [])
        out["compressed_mb"] = round(sum(l.get("size", 0) for l in layers or []) / 1e6, 1)
    return out


def main(path: str) -> None:
    ids = [json.loads(line)["instance_id"] for line in open(path) if line.strip()]
    with ThreadPoolExecutor(16) as ex:
        for row in ex.map(check, ids):
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
