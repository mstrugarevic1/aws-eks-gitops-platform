#!/usr/bin/env bash
# Creates the remote Terraform backend for an environment: an S3 bucket for
# state and its native lock file. Run once per environment before
# `terraform init`. Safe to re-run; an existing bucket is kept and its settings
# are applied again.
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo "Usage: $0 <project> <env> <aws-region>" >&2
  exit 1
fi

project="$1"
env="$2"
region="$3"

# Resource names are derived so each account/env gets a unique, predictable set.
# The account ID keeps the bucket name globally unique.
account_id="$(aws sts get-caller-identity --query Account --output text)"
bucket="${project}-${env}-tfstate-${account_id}"
backend_file="$(dirname "$0")/backend-${env}.hcl"

echo "Bootstrapping Terraform backend for ${project}/${env} in ${region}"

# Create the state bucket. us-east-1 rejects a LocationConstraint, so it needs
# a separate call from every other region.
if aws s3api head-bucket --bucket "$bucket" 2>/dev/null; then
  echo "S3 bucket already exists: ${bucket}"
else
  echo "Creating S3 bucket: ${bucket}"
  if [ "$region" = "us-east-1" ]; then
    aws s3api create-bucket --bucket "$bucket" --region "$region"
  else
    aws s3api create-bucket \
      --bucket "$bucket" \
      --region "$region" \
      --create-bucket-configuration LocationConstraint="$region"
  fi
fi

# Versioning lets you recover a previous state file if one is corrupted.
echo "Enabling bucket versioning"
aws s3api put-bucket-versioning \
  --bucket "$bucket" \
  --versioning-configuration Status=Enabled

# State can contain sensitive values, so encrypt at rest and block all public access.
echo "Enabling bucket encryption"
aws s3api put-bucket-encryption \
  --bucket "$bucket" \
  --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

echo "Blocking public access on state bucket"
aws s3api put-public-access-block \
  --bucket "$bucket" \
  --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

echo "Denying requests without TLS"
aws s3api put-bucket-policy \
  --bucket "$bucket" \
  --policy '{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::'"$bucket"'","arn:aws:s3:::'"$bucket"'/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}'

# Old state versions stay recoverable for 90 days.
echo "Expiring noncurrent versions after 90 days"
aws s3api put-bucket-lifecycle-configuration \
  --bucket "$bucket" \
  --lifecycle-configuration '{"Rules":[{"ID":"expire-noncurrent-versions","Status":"Enabled","Filter":{"Prefix":""},"NoncurrentVersionExpiration":{"NoncurrentDays":90}}]}'

# Write the generated values into the backend config that `terraform init` reads.
cat >"$backend_file" <<EOF
bucket       = "${bucket}"
key          = "${project}/${env}/terraform.tfstate"
region       = "${region}"
use_lockfile = true
encrypt      = true
EOF

echo
echo "Backend config written to ${backend_file}"
echo
echo "Next steps:"
echo "  make init ENV=${env} AWS_REGION=${region}"
echo "  make plan ENV=${env} AWS_REGION=${region}"
