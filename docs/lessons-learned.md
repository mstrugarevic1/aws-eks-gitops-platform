# Lessons Learned

Problems found during the first deployment to `dev`, with the cause and the fix.

## The Account Already Had A GitHub OIDC Provider

- Problem: foundation would fail, because an AWS account can have only one provider
  for GitHub and another project had already created it.
- Fix: `create_github_oidc_provider=false` makes foundation read the existing one.
  Importing it would be wrong: destroy would then remove it for the other project.

## Deployment Does Not Work As The Root User

- Problem: Terraform assumes `platform-terraform-deploy`, and AWS does not allow the
  root user to assume roles.
- Fix: run the deployment as an IAM admin user or role.

## GitHub Actions Could Not Assume The AWS Role

- Problem: `Not authorized to perform sts:AssumeRoleWithWebIdentity`. GitHub sent the
  repository as `owner@id/name@id`, and the role trusted `owner/name`.
- Fix: `github_repo` in foundation uses the value from the OIDC subject.

## Chart Downloads Failed In CI

- Problem: `public.ecr.aws` answered `429 Data limit exceeded`. The limit is per IP
  address, and GitHub runners share theirs.
- Fix: CI caches the charts until `components.json` changes.

## Tests Rejected A Configured Environment

- Problem: the tests required placeholders in every `environment.json`, but ArgoCD
  needs the real values in Git.
- Fix: an environment with placeholders must fail validation, and a configured one must
  pass.

## External Secrets Could Not Sign In To AWS

- Problem: `ServiceAccount "external-secrets" not found`. The chart named it after the
  Helm release, `dev-external-secrets`. The IAM role and the `ClusterSecretStore`
  expect `external-secrets`.
- Fix: the name is set in the chart values, and a test compares it with the store.

## Log Collection Was Missing On Full Nodes

- Problem: a `t3.medium` node runs at most 17 pods. Both managed nodes were full
  before Alloy started. A DaemonSet pod belongs to one node, so Karpenter cannot help.
- Fix: Alloy has the priority `system-node-critical` and takes the place of a pod that
  can run on another node.

## Verification Looked For The Wrong Deployment

- Problem: `make verify` reported External Secrets as missing while it was running. The
  chart names the Deployment `<env>-external-secrets`.
- Fix: the script uses that name.

## The Application Stops During A Password Rotation

- Problem: after a manual RDS password rotation, `/readyz` returned 503 for about two
  minutes. The old password stops working at once, and the new one reached the pods
  only after External Secrets and Reloader had run.
- Status: accepted for this project. The application recovers without manual steps. To
  avoid the gap, it would have to read the password from Secrets Manager itself.

## A Log Group Stayed After Destroy

- Problem: EKS creates `/aws/eks/<cluster>/cluster` itself. Terraform did not know about
  it, so it stayed after destroy, and its logs never expire.
- Fix: Terraform creates the log group, with 30 days of retention.
