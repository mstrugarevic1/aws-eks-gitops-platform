#!/usr/bin/env bash
# Fails unless kubectl points at the cluster of the given environment, so a
# command for one environment never runs against another cluster.
#
# Usage: scripts/check-context.sh <env>
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 <env>" >&2
  exit 1
fi

env="$1"
# make sets this; the default covers running the script directly.
export TF_DATA_DIR="${TF_DATA_DIR:-.terraform/${env}}"

if ! cluster="$(terraform -chdir=terraform/stack output -raw eks_cluster_name 2>/dev/null)" || [ -z "$cluster" ]; then
  echo "Terraform output 'eks_cluster_name' is not available. Run 'make init ENV=${env}' first." >&2
  exit 1
fi

context="$(kubectl config current-context 2>/dev/null || true)"
# `make kubeconfig` names the context after the cluster ARN, which ends in /<name>.
case "$context" in
  "$cluster" | */"$cluster") ;;
  *)
    echo "kubectl context '${context:-none}' is not cluster ${cluster}. Run 'make kubeconfig ENV=${env}' first." >&2
    exit 1
    ;;
esac
