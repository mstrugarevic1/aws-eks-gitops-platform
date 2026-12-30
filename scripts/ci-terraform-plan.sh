#!/usr/bin/env bash
# Plans terraform/platform in GitHub Actions. Writes the backend config and the
# tfvars file, which are not in Git, saves the plan as terraform/platform/tfplan and
# shows it in the job summary.
#
# Usage: TFVARS=<content> scripts/ci-terraform-plan.sh <env> [terraform plan options]
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <env> [terraform plan options]" >&2
  exit 1
fi

env="$1"
shift
env_json="gitops/environments/${env}/environment.json"

[ -n "${TFVARS:-}" ] || {
  echo "The TFVARS_${env} repository secret is not set" >&2
  exit 1
}
printf '%s\n' "$TFVARS" >"terraform/platform/${env}.tfvars"

# Same name as in terraform/bootstrap. The cluster is called <project>-<env>.
cluster="$(jq -er .aws.clusterName "$env_json")"
region="$(jq -er .aws.region "$env_json")"
project="${cluster%"-${env}"}"
account_id="$(aws sts get-caller-identity --query Account --output text)"

terraform -chdir=terraform/platform init \
  -backend-config="bucket=${project}-${env}-tfstate-${account_id}" \
  -backend-config="region=${region}"

# Exit code 2 means the plan has changes.
status=0
terraform -chdir=terraform/platform plan \
  -var-file="${env}.tfvars" -out=tfplan -detailed-exitcode "$@" >/dev/null || status=$?
[ "$status" -eq 0 ] || [ "$status" -eq 2 ] || exit "$status"

plan="$(terraform -chdir=terraform/platform show -no-color tfplan)"
{
  echo "changes=$([ "$status" -eq 2 ] && echo true || echo false)"
  echo "digest=$(printf '%s' "$plan" | sha256sum | cut -d' ' -f1)"
} >>"$GITHUB_OUTPUT"

printf '%s\n' "$plan"
# A job summary is limited to 1 MiB. The full plan is always in the log.
{
  echo "### Terraform plan: ${env}"
  echo
  printf '%s\n' "$plan" | grep -E '^(Plan:|No changes)' || true
  echo
  echo '<details><summary>Show plan</summary>'
  echo
  echo '```'
  printf '%s\n' "${plan:0:900000}"
  echo
  echo '```'
  echo
  echo '</details>'
} >>"$GITHUB_STEP_SUMMARY"
