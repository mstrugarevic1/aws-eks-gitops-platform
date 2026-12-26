#!/usr/bin/env bash
# Deletes the Terraform backend created by bootstrap.sh (the state S3 bucket with
# all object versions). Run only after `terraform destroy`, once the state is no
# longer needed. Requires DELETE_TERRAFORM_BACKEND as the last argument.
set -euo pipefail

if [ "$#" -ne 4 ]; then
  echo "Usage: $0 <project> <env> <aws-region> DELETE_TERRAFORM_BACKEND" >&2
  echo "This deletes Terraform backend resources only. It is for disposable-environment cleanup." >&2
  exit 1
fi

project="$1"
env="$2"
region="$3"
confirmation="$4"

if [ "$confirmation" != "DELETE_TERRAFORM_BACKEND" ]; then
  echo "Refusing to delete backend. Pass DELETE_TERRAFORM_BACKEND as the final argument." >&2
  exit 1
fi

account_id="$(aws sts get-caller-identity --query Account --output text)"
bucket="${project}-${env}-tfstate-${account_id}"

echo "WARNING: deleting Terraform state is dangerous."
echo "This removes only backend resources created by bootstrap, not application infrastructure."
echo "Bucket: ${bucket}"

if aws s3api head-bucket --bucket "$bucket" 2>/dev/null; then
  echo "Emptying and deleting S3 bucket: ${bucket}"
  # The bucket is versioned, so every version and delete marker must go before
  # delete-bucket works. Each pass lists and deletes one page (up to 1000).
  batch="$(mktemp)"
  trap 'rm -f "$batch"' EXIT
  while true; do
    aws s3api list-object-versions --bucket "$bucket" --region "$region" --no-paginate --output json |
      jq '{Objects: [(.Versions // [])[], (.DeleteMarkers // [])[] | {Key, VersionId}], Quiet: true}' >"$batch"
    # The file is empty when the CLI prints nothing for an empty bucket.
    if [ ! -s "$batch" ] || jq -e '.Objects | length == 0' "$batch" >/dev/null; then
      break
    fi
    # delete-objects exits 0 even when single keys fail, so check its output.
    result="$(aws s3api delete-objects --bucket "$bucket" --region "$region" --delete "file://${batch}" --output json)"
    if printf '%s' "$result" | jq -e '(.Errors // []) | length > 0' >/dev/null; then
      echo "Could not delete some object versions:" >&2
      printf '%s\n' "$result" >&2
      exit 1
    fi
  done
  aws s3api delete-bucket --bucket "$bucket" --region "$region"
else
  echo "S3 bucket not found: ${bucket}"
fi
