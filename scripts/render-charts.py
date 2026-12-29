#!/usr/bin/env python3
"""Render every chart in components.json the way ArgoCD does and check the result.

Usage: scripts/render-charts.py <output-dir>

Uses the pinned chart versions and the committed values of every environment.
Needs helm, PyYAML and network access to the chart repositories. The output
directory can then be passed to kubeconform.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

import gitops

KUBE_VERSION = "1.35.0"
MAX_NAME_LENGTH = 63
# Client-side apply stores the whole object in an annotation, which Kubernetes
# limits to 256 KiB in total.
MAX_CLIENT_SIDE_APPLY_BYTES = 262144


def pull(source, charts_dir):
    target = charts_dir / f"{source['chart']}-{source['targetRevision']}"
    if not target.is_dir():
        # ArgoCD writes OCI registries without a scheme.
        if source["repoURL"].startswith("https://"):
            chart = [source["chart"], "--repo", source["repoURL"]]
        else:
            chart = [f"oci://{source['repoURL']}/{source['chart']}"]
        command = (
            ["helm", "pull", *chart]
            + ["--version", source["targetRevision"], "--untar", "--untardir", str(target)]
        )
        # Public registries limit requests per IP, and CI runners share theirs.
        for delay in (5, 20, 45):
            if subprocess.run(command).returncode == 0:
                break
            time.sleep(delay)
        else:
            subprocess.run(command, check=True)
    return target / source["chart"]


def render(env, component, charts_dir):
    source = component["source"]
    if "chart" in source:
        chart = pull(source, charts_dir)
        values_dir = gitops.ROOT
    else:
        chart = values_dir = gitops.ROOT / gitops.repo_path(env, source["path"])

    spec = gitops.app_manifest(env, component)["spec"]
    helm = (spec["sources"][0] if "sources" in spec else spec["source"]).get("helm", {})
    command = ["helm", "template", gitops.app_name(env, component), str(chart)]
    command += ["--namespace", spec["destination"]["namespace"]]
    command += ["--include-crds", "--kube-version", KUBE_VERSION]
    for path in helm.get("valueFiles", []):
        command += ["--values", str(values_dir / path.removeprefix("$values/"))]
    for parameter in helm.get("parameters", []):
        command += ["--set", f"{parameter['name']}={parameter['value']}"]
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout


def problems(objects, server_side_apply):
    found = []
    for item in objects:
        kind, name = item["kind"], item["metadata"]["name"]
        if kind == "CustomResourceDefinition":
            size = len(json.dumps(item, separators=(",", ":")).encode())
            if size > MAX_CLIENT_SIDE_APPLY_BYTES and not server_side_apply:
                found.append(f"{kind} {name} is {size} bytes and needs serverSideApply")
        elif len(name) > MAX_NAME_LENGTH:
            found.append(f"{kind} {name} is {len(name)} characters, the limit is {MAX_NAME_LENGTH}")
    return found


def is_chart(env, component):
    source = component["source"]
    return "chart" in source or (gitops.ROOT / gitops.repo_path(env, source["path"]) / "Chart.yaml").is_file()


def main():
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} <output-dir>")
    import yaml  # Only needed here, so the tests run without it.

    output = Path(sys.argv[1])
    manifests = output / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)

    errors = []
    for env_name in gitops.registered_envs():
        env = gitops.env_config(env_name)
        for component in gitops.components():
            if not gitops.nested_get(env, component["enabledKey"]) or not is_chart(env, component):
                continue
            app = gitops.app_name(env, component)
            text = render(env, component, output / "charts")
            (manifests / f"{app}.yaml").write_text(text)
            objects = [item for item in yaml.safe_load_all(text) if item]
            errors += [f"{app}: {p}" for p in problems(objects, component.get("serverSideApply", False))]
            print(f"rendered {app}: {len(objects)} objects")

    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
