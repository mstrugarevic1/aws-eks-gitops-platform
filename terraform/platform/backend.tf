# The bucket and its region are passed to terraform init: the bucket name
# contains the AWS account ID.
terraform {
  backend "s3" {
    key          = "my-platform/dev/terraform.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}
