# EKS GitOps Platform: Deployment Guide

This is the single deployment guide for one environment. The examples use
`dev`; repeat the same flow with `ENV=staging` or `ENV=production` after
creating the matching `terraform/environments/<env>.tfvars` file.

## Table Of Contents

1. [Prerequisites](#1-prerequisites)
2. [Credentials And Permissions](#2-credentials-and-permissions)
3. [Networking Requirements](#3-networking-requirements)
4. [Environment-Specific Values](#4-environment-specific-values)
5. [Bootstrap Terraform State](#5-bootstrap-terraform-state)
6. [Plan And Apply AWS Infrastructure](#6-plan-and-apply-aws-infrastructure)
7. [Configure kubectl](#7-configure-kubectl)
8. [Fill The Application Secret](#8-fill-the-application-secret)
9. [Build And Point The Example App Image](#9-build-and-point-the-example-app-image)
10. [Install ArgoCD](#10-install-argocd)
11. [Configure GitOps Values](#11-configure-gitops-values)
12. [Give ArgoCD Repository Access](#12-give-argocd-repository-access)
13. [DNS And HTTPS](#13-dns-and-https)
14. [Apply The Root Application](#14-apply-the-root-application)
15. [Expected Deployment Flow](#15-expected-deployment-flow)
16. [Verify The Deployment](#16-verify-the-deployment)
17. [Destroy](#17-destroy)
18. [Deployment Verification Checklist](#18-deployment-verification-checklist)

## 1. Prerequisites

Run the local prerequisite check first:

```bash
make prerequisites
```

This checks for `aws`, `terraform`, `kubectl`, `helm`, `jq`, `python3`,
`openssl`, and working AWS STS credentials.

Required before continuing:

- AWS credentials in the shell that can call `aws sts get-caller-identity`.
- Terraform 1.11 or newer and the other command-line tools checked by
  `make prerequisites`.
- A fork of this repository. ArgoCD reads from the remote repository, so set
  `repoURL` in `gitops/environments/<env>/environment.json` to your fork before
  [step 11](#11-configure-gitops-values).
- A target AWS account, and admin credentials for it to create the deployment role
  in [step 2](#2-credentials-and-permissions).
- ACM certificate ARNs if AWS Client VPN is enabled.

Optional:

- Docker, if building the example application image locally with
  `make build-app`.
- A GitHub Actions environment and ECR push role, if using
  `.github/workflows/build-app.yml` instead of local image builds.

If `make prerequisites` fails on AWS credentials, fix the local AWS profile or
session before running Terraform.

EKS, the NAT Gateway, RDS, Client VPN, and the ALB cost money while they run.

## 2. Credentials And Permissions

Terraform uses two identities:

- The current shell identity bootstraps the Terraform backend and starts the
  run.
- Terraform then assumes `deployment_role_arn` from the environment tfvars file
  before creating the stack.

Do not use the root user: AWS does not allow it to assume roles.

Required values:

```hcl
aws_account_id = "111111111111"

deployment_role_arn = (
  "arn:aws:iam::111111111111:role/platform-terraform-deploy"
)
```

The stack checks that the assumed identity resolves to `aws_account_id`.

`terraform/foundation` creates the deployment role, a read-only plan role, the
ECR role, and the GitHub OIDC provider. Apply it once per AWS account with admin
credentials for that account:

```bash
terraform -chdir=terraform/foundation init
terraform -chdir=terraform/foundation apply -state=dev.tfstate \
  -var github_repo=<repository-in-oidc-subject> \
  -var github_environment=dev \
  -var stack_name=my-platform-dev \
  -var ecr_repository_name=my-platform-dev/example-app \
  -var aws_region=us-east-1
```

GitHub puts the repository in the OIDC subject as `owner/name` or, with immutable
subjects, as `owner@id/name@id`. The roles accept only an exact match. Read the
value for `github_repo` with:

```bash
gh api repos/<owner>/aws-eks-gitops-platform/actions/oidc/customization/sub \
  --jq '.sub_claim_prefix | ltrimstr("repo:")'
```

An account can have only one GitHub OIDC provider. If this command lists
`token.actions.githubusercontent.com`, add
`-var create_github_oidc_provider=false` to the apply:

```bash
aws iam list-open-id-connect-providers
```

Use the `terraform_deploy_role_arn` output as `deployment_role_arn`. Foundation
has no remote backend, so its state is local. Use a separate state file for each
account and keep it.

If `make plan` reports an unexpected AWS account, check the active identity:

```bash
aws sts get-caller-identity
```

If Terraform cannot assume the deployment role, check the role trust policy:

```bash
aws sts assume-role \
  --role-arn arn:aws:iam::<account-id>:role/platform-terraform-deploy \
  --role-session-name terraform-check \
  --query AssumedRoleUser.Arn \
  --output text
```

ArgoCD access to a private repository is configured later in
[Give ArgoCD Repository Access](#12-give-argocd-repository-access).

## 3. Networking Requirements

Choose non-overlapping CIDRs for environments that may later be connected
through peering, Transit Gateway, VPN, Direct Connect, shared services, or
centralized operations access.

Required subnet layout:

- Public subnets: internet-facing load balancers and NAT gateways.
- Private subnets: EKS nodes and Client VPN target network associations.
- Database subnets: isolated RDS subnet group with no default route.

Use a CIDR calculator when choosing ranges:

```bash
ipcalc 10.10.0.0/16
```

The example environment keeps the EKS API private:

```hcl
eks_endpoint_public_access = false
eks_public_access_cidrs    = []
```

With private EKS access, operators must connect through AWS Client VPN before
using `kubectl`.

Optional public EKS access:

```hcl
eks_endpoint_public_access = true
eks_public_access_cidrs    = ["203.0.113.10/32"]
```

Only use public access with real operator or VPN egress CIDRs.

## 4. Environment-Specific Values

Create the ignored tfvars file for the environment:

```bash
cp terraform/environments/dev.tfvars.example terraform/environments/dev.tfvars
```

Edit `terraform/environments/dev.tfvars`. This is the authoritative example for
the required environment values:

```hcl
project     = "my-platform"
environment = "dev"

aws_region = "us-east-1"
azs        = ["us-east-1a", "us-east-1b"]

aws_account_id = "111111111111"

deployment_role_arn = (
  "arn:aws:iam::111111111111:role/platform-terraform-deploy"
)

vpc_cidr              = "10.10.0.0/16"
public_subnet_cidrs   = ["10.10.1.0/24", "10.10.2.0/24"]
private_subnet_cidrs  = ["10.10.11.0/24", "10.10.12.0/24"]
database_subnet_cidrs = ["10.10.21.0/24", "10.10.22.0/24"]

nat_gateway_strategy = "single"

eks_endpoint_public_access = false
eks_public_access_cidrs    = []

client_vpn = {
  enabled                    = true
  client_cidr_block          = "10.255.0.0/22"
  server_certificate_arn     = "arn:aws:acm:us-east-1:111111111111:certificate/server-certificate-id"
  root_certificate_chain_arn = "arn:aws:acm:us-east-1:111111111111:certificate/client-root-certificate-id"
  split_tunnel               = true
  dns_servers                = []
}

cluster_admin_role_arns  = []
cluster_viewer_role_arns = []

kubernetes_version  = "1.35"
node_instance_types = ["t3.medium"]
node_desired_size   = 2
node_min_size       = 2
node_max_size       = 3

rds_instance_class        = "db.t4g.micro"
rds_allocated_storage     = 20
rds_backup_retention_days = 3
rds_username              = "app"
rds_db_name               = "app"
rds_multi_az              = false
rds_deletion_protection   = false
rds_skip_final_snapshot   = true

ecr_force_delete         = true
app_secret_recovery_days = 0

alarm_email = ""

hosted_zone_name = "example.com"
app_domain_name  = "app.dev.example.com"
```

`project` and `environment` form names such as `my-platform-dev` and
`my-platform/dev/example-app`. `project` must match `PROJECT` when running
`make bootstrap`.

For environments that hold data, use safer lifecycle values:

```hcl
ecr_force_delete         = false
app_secret_recovery_days = 30
rds_deletion_protection  = true
rds_skip_final_snapshot  = false
```

Optional Client VPN connection logging requires an existing CloudWatch log group
and stream:

```hcl
client_vpn_connection_logging = {
  enabled               = true
  cloudwatch_log_group  = "/aws/client-vpn/my-platform-production"
  cloudwatch_log_stream = "connections"
}
```

The managed node group is small and fixed. It runs Karpenter and system pods, one
Karpenter replica per node, so keep at least two nodes. Karpenter adds nodes for
everything else, up to 32 vCPU in total. The limit and the pinned AMI version are
in `karpenter_manifests` in `scripts/gitops.py`.

Before a Kubernetes upgrade, check that the Karpenter version supports it, and
update `eks_addon_versions` in `terraform/stack/variables.tf` together with
`kubernetes_version`.

### Client VPN Certificates

Terraform references ACM certificate ARNs; it does not create or store private
keys. If you do not already have Client VPN certificates, generate them outside
this repository and import them into ACM in the same Region as the VPN endpoint:

```bash
git clone https://github.com/OpenVPN/easy-rsa.git /tmp/easy-rsa
cd /tmp/easy-rsa/easyrsa3
./easyrsa init-pki
./easyrsa build-ca nopass
./easyrsa --san=DNS:server build-server-full server nopass
./easyrsa build-client-full client1.domain.tld nopass

mkdir -p /tmp/client-vpn-pki
cp pki/ca.crt /tmp/client-vpn-pki/
cp pki/issued/server.crt /tmp/client-vpn-pki/
cp pki/private/server.key /tmp/client-vpn-pki/
cp pki/issued/client1.domain.tld.crt /tmp/client-vpn-pki/
cp pki/private/client1.domain.tld.key /tmp/client-vpn-pki/
cd /tmp/client-vpn-pki

aws acm import-certificate \
  --certificate fileb://server.crt \
  --private-key fileb://server.key \
  --certificate-chain fileb://ca.crt
```

Use the returned ACM certificate ARN for both `server_certificate_arn` and
`root_certificate_chain_arn` when the server and client certificates are signed
by the same CA. Keep client certificate and private key files outside git.

## 5. Bootstrap Terraform State

Run once per environment:

```bash
make bootstrap ENV=dev AWS_REGION=us-east-1 PROJECT=my-platform
```

This creates or reuses:

- S3 bucket: Terraform state and its lock file
- `bootstrap/backend-dev.hcl`: ignored backend config read by `make init`

If `make init ENV=dev` later cannot read `bootstrap/backend-dev.hcl`, rerun the
bootstrap command above.

## 6. Plan And Apply AWS Infrastructure

Initialize, validate, review, and apply:

```bash
make init ENV=dev
make validate ENV=dev
make plan ENV=dev
make apply ENV=dev
```

Each environment keeps its own Terraform data in
`terraform/stack/.terraform/<env>`, so run `make init` once for every `ENV`.

Read the plan before applying. A new environment should show VPC, subnets,
routing, EKS, managed node groups, Client VPN when enabled, RDS, ECR, IAM,
IRSA roles, Secrets Manager entries, and CloudWatch resources.

If Terraform fails because the backend is missing, return to
[Bootstrap Terraform State](#5-bootstrap-terraform-state).

### Terraform In GitHub Actions

`.github/workflows/terraform.yml` plans on every pull request that changes the
stack. The plan is in the job summary of the check. After a merge, apply waits for
approval and stops if the plan changed in the meantime. An environment without
`TF_PLAN_ROLE_ARN_<ENV>` is skipped.

Set it up once per environment, after [step 5](#5-bootstrap-terraform-state):

1. In the repository settings, create the GitHub Environment `dev-apply` with
   yourself as required reviewer.
2. Set the variables and the secret, with the role ARNs from foundation:

   ```bash
   gh variable set TF_PLAN_ROLE_ARN_DEV --body <terraform_plan_role_arn>
   gh variable set TF_DEPLOY_ROLE_ARN_DEV --body <terraform_deploy_role_arn>
   gh secret set TFVARS_DEV < terraform/environments/dev.tfvars
   ```

Set the secret again whenever `dev.tfvars` changes. Plans of a public repository
are public. `alarm_email` and `eks_public_access_cidrs` are hidden in them.

## 7. Configure kubectl

If the EKS endpoint is private, export and import the Client VPN profile after
Terraform creates the endpoint:

```bash
aws ec2 export-client-vpn-client-configuration \
  --client-vpn-endpoint-id "$(cd terraform/stack && TF_DATA_DIR=.terraform/dev terraform output -raw client_vpn_endpoint_id)" \
  --output text > /tmp/client-vpn-dev.ovpn

cat >> /tmp/client-vpn-dev.ovpn <<'EOF'
cert /tmp/client-vpn-pki/client1.domain.tld.crt
key /tmp/client-vpn-pki/client1.domain.tld.key
EOF
```

Import `/tmp/client-vpn-dev.ovpn` into AWS VPN Client, then connect the VPN.
The exported VPN profile does not include a client private key, so keep the
client certificate and key files outside this repository.

Write kubeconfig for the cluster:

```bash
make kubeconfig ENV=dev
kubectl get nodes
```

The Makefile reads the cluster name, region, and deployment role from Terraform
outputs. Terraform creates the cluster with `deployment_role_arn`, so that role
always has access to the Kubernetes API, and `kubectl` assumes it by default.

To use your own role, add its ARN to `cluster_admin_role_arns` (full access) or
`cluster_viewer_role_arns` (read-only, without Secrets) in the tfvars file, apply,
and select it:

```bash
# kubectl assumes this role
make kubeconfig ENV=dev ROLE_ARN=arn:aws:iam::111111111111:role/my-role
# the shell already runs as a role with access
make kubeconfig ENV=dev ROLE_ARN=
```

If `kubectl` returns `Unauthorized`, the role has no access entry, or the shell
identity cannot assume it. Check the trust policy as described in
[Credentials And Permissions](#2-credentials-and-permissions).

If `kubectl` times out, check the cluster endpoint mode and Client VPN endpoint:

```bash
aws eks describe-cluster --name my-platform-dev \
  --query 'cluster.resourcesVpcConfig'
aws ec2 describe-client-vpn-endpoints \
  --query 'ClientVpnEndpoints[].ClientVpnEndpointId'
aws ec2 describe-client-vpn-target-networks \
  --client-vpn-endpoint-id cvpn-endpoint-id
```

Confirm the VPN is connected, `client_vpn.enabled = true`, the certificate ARNs
are real, and the endpoint has target network associations.

## 8. Fill The Application Secret

Terraform creates the application secret empty so database credentials do not
land in Terraform state. Fill it with the RDS connection settings and a signing
key:

```bash
make configure-app-secret ENV=dev
```

The script writes `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, and
`APP_SECRET_KEY` to the existing Secrets Manager secret. It does not print secret
values.

The database password is not copied. External Secrets reads it from the
RDS-managed secret every minute and builds `DATABASE_URL`. When RDS rotates the
password, Reloader restarts the application pods. The application was unavailable for
about two minutes when this was tested. RDS rotates the password every seven days by
default.

## 9. Build And Point The Example App Image

Build and push the example app image:

```bash
make build-app ENV=dev TAG=0.1.0
```

Then point the environment at that immutable ECR tag:

```bash
make set-image-tag ENV=dev TAG=0.1.0
```

`set-image-tag` updates GitOps environment config and renders manifests.

After this first image, GitHub Actions does the rest:

- `build-app.yml`: a merge to `main` that changes `app/` builds, tests
  and scans the image, pushes it as `sha-<commit>`, and commits the new tag for `dev`.
- `promote-app.yml`: run it by hand and choose `staging` or `production`. It
  copies the image from the previous environment without a rebuild and links to
  the pull request to open. Merging that pull request deploys the image.

An image with a fixable HIGH or CRITICAL vulnerability is not pushed, by the
workflow or by `make build-app`.

Until these variables are set, both workflows skip the AWS steps. The ECR role
comes from [step 2](#2-credentials-and-permissions).

Create a GitHub Environment with the same name as `ENV` and set these variables
in it:

- `AWS_ECR_PUSH_ROLE_ARN`: the `ecr_push_role_arn` output of foundation
- `AWS_REGION`: `aws_region` from the environment tfvars file
- `ECR_REPOSITORY_NAME`: the `ecr_repository_name` output of `terraform/stack`

## 10. Install ArgoCD

Install ArgoCD with Helm:

```bash
make deploy-argocd ENV=dev
```

ArgoCD is installed first by Helm. After that, ArgoCD manages add-ons and
workloads from the GitOps files.

## 11. Configure GitOps Values

Write Terraform outputs into GitOps environment config and validate the render:

```bash
make configure-gitops-values ENV=dev
make gitops-validate ENV=dev
```

This updates `gitops/environments/dev/environment.json` with values such as
cluster name, region, VPC ID, subnet CIDRs, role ARNs, ECR URL, the application secret path,
and the ARN of the RDS-managed secret.

Alertmanager alerts are off by default. To get them by email, set `alarm_email` in
the environment tfvars file, set `alerts.email` to `true` in `environment.json`,
and run `make gitops-render ENV=dev`. Confirm the subscription email that AWS
sends, or no alert arrives. Do not commit the email address.

Production GitOps tracks the `production` branch by default. Create that branch
or change `targetRevision` in `gitops/environments/production/environment.json`
to the release tag or commit SHA you want ArgoCD to reconcile.

Commit and push the GitOps changes:

```bash
git add gitops/
git commit -m "Configure dev GitOps values"
git push
```

ArgoCD reconciles from the remote Git repository, not the local working tree.

## 12. Give ArgoCD Repository Access

Needed only for a private repository with an SSH `repoURL`. Skip this step for a
public HTTPS repository, which is the default.

Create a deploy key outside this repository and register it:

```bash
make configure-argocd-repository ENV=dev SSH_KEY_FILE=~/.ssh/argocd_deploy_key
```

The private key is read by `kubectl` and is not written to the repository.

If ArgoCD Applications stay `Unknown`, check `repoURL` and the repository
credentials:

```bash
kubectl -n argocd get secret -l argocd.argoproj.io/secret-type=repository
kubectl -n argocd logs deploy/argocd-repo-server --tail=50
```

## 13. DNS And HTTPS

There is nothing to do by hand. Terraform requests an ACM certificate for
`app_domain_name` and validates it through DNS. external-dns creates the record
that points the name to the ALB, and the ALB redirects HTTP to HTTPS.

The public hosted zone `hosted_zone_name` must already exist in the same AWS
account, and the domain must use its name servers:

```bash
aws route53 list-hosted-zones-by-name --dns-name <hosted_zone_name>
dig +short NS <hosted_zone_name>
```

Terraform and external-dns only add records to the zone. external-dns removes only
records that it created. If the certificate stays in `Pending validation`, the
name servers do not match.

## 14. Apply The Root Application

Apply the root ArgoCD Application:

```bash
make apply-argocd-apps ENV=dev
```

This applies `gitops/environments/dev/root-app.yaml`. ArgoCD then reconciles the
child Applications for add-ons and workloads.

The application namespace denies all traffic by default. The application accepts
only the ALB and the metrics scraper, and reaches only DNS and the database.
Anything else needs a rule in
`gitops/apps/example-app/chart/templates/networkpolicy.yaml`.

If the application pod is missing database environment variables, check the
ExternalSecret:

```bash
kubectl get externalsecrets -A
kubectl -n external-secrets logs deploy/external-secrets --tail=50
kubectl -n example-app describe externalsecret example-app
```

If it is not ready, rerun:

```bash
make configure-app-secret ENV=dev
make configure-gitops-values ENV=dev
make gitops-validate ENV=dev
git add gitops/
git commit -m "Refresh dev GitOps values"
git push
```

Then let ArgoCD sync again.

## 15. Expected Deployment Flow

The expected flow is:

1. Local tooling and AWS identity pass prerequisite checks.
2. Environment tfvars exists and contains real account, role, network, EKS,
   Client VPN, node, RDS, ECR, and secret lifecycle values.
3. Terraform backend exists and `make init` can read `bootstrap/backend-dev.hcl`.
4. Terraform applies the AWS infrastructure.
5. Operators connect to the cluster through Client VPN when the EKS endpoint is
   private.
6. The application secret is populated from RDS outputs.
7. The app image is pushed to ECR and the GitOps image tag is updated.
8. ArgoCD is installed, reads the remote Git repository, and reconciles child
   Applications.
9. `make verify ENV=dev` passes.

## 16. Verify The Deployment

Run the read-only verification script:

```bash
make verify ENV=dev
```

Useful direct checks:

```bash
kubectl get nodes
kubectl get pods -A
kubectl get applications -n argocd
kubectl get externalsecrets -A
kubectl get ingress -A
```

`make verify` checks AWS identity, Terraform region output, kubectl context,
node readiness, ArgoCD Applications, External Secrets, application Deployment,
Service, optional Ingress, and observability pods/PVCs.

Call the application:

```bash
APP_HOST="$(jq -r .exampleApp.host gitops/environments/dev/environment.json)"
curl -i "https://${APP_HOST}/healthz"
curl -i "https://${APP_HOST}/readyz"
```

If the name does not resolve, check external-dns:

```bash
kubectl -n kube-system logs deploy/external-dns --tail=50
```

Open the ArgoCD UI at `https://localhost:8080` as `admin`. It uses a self-signed
certificate:

```bash
kubectl -n argocd get secret argocd-initial-admin-secret \
  -o jsonpath='{.data.password}' | base64 --decode
kubectl -n argocd port-forward svc/argocd-server 8080:443
```

Open Grafana at `http://localhost:3000` as `admin`. External Secrets generates the
password once and keeps it in the `grafana-admin` Secret. The Service name starts
with the environment name:

```bash
kubectl -n observability get secret grafana-admin \
  -o jsonpath='{.data.admin-password}' | base64 --decode
kubectl -n observability port-forward svc/dev-observability-vm-stack-grafana 3000:80
```

## 17. Destroy

Destroy Kubernetes-managed AWS resources before Terraform tears down the VPC:

```bash
make destroy-gitops ENV=dev
kubectl get ingress -A
make destroy ENV=dev
```

`make destroy-gitops` deletes the Applications in reverse order and waits for each
step. Karpenter nodes are removed before Karpenter itself. If it stops at
`Karpenter nodes to be removed`, look for a PodDisruptionBudget that blocks the
drain:

```bash
kubectl get nodeclaims
kubectl get pdb -A
```

Do not continue with `make destroy` before it passes, or EC2 instances and load
balancers stay behind.

If `make destroy-gitops` stops because PVCs remain, delete them before
`make destroy`. Warning: this permanently deletes the stored logs and metrics.

```bash
kubectl -n observability get pvc
kubectl -n observability delete pvc --all
kubectl get pv
```

Repeat `kubectl get pv` until no volume with an `observability` claim is listed.
The EBS CSI driver deletes the EBS volumes and needs the running cluster for
that. Then run `make destroy-gitops ENV=dev` again, and `make destroy ENV=dev`
after it passes.

If RDS deletion protection blocks destroy, set these values, apply them, then
destroy:

```hcl
rds_deletion_protection = false
rds_skip_final_snapshot = true
```

```bash
make plan ENV=dev
make apply ENV=dev
make destroy ENV=dev
```

Use a final snapshot for environments that hold data.

Useful post-destroy checks:

```bash
aws elbv2 describe-load-balancers
aws rds describe-db-instances
aws eks list-clusters
aws ec2 describe-instances \
  --filters Name=tag-key,Values=karpenter.sh/nodepool \
  --query 'Reservations[].Instances[].[InstanceId,State.Name]'
aws ec2 describe-volumes \
  --filters Name=tag:ebs.csi.aws.com/cluster,Values=true \
  --query 'Volumes[].[VolumeId,State,Size]'
```

The GitHub workflows still use the environment. Turn them off, or the next merge
plans the whole stack again and the image push fails:

```bash
gh variable delete TF_PLAN_ROLE_ARN_DEV
gh variable delete TF_DEPLOY_ROLE_ARN_DEV
gh secret delete TFVARS_DEV
gh variable delete AWS_ECR_PUSH_ROLE_ARN --env dev
```

Destroy the Terraform backend only after the environment state is no longer
needed:

```bash
./bootstrap/destroy-bootstrap.sh my-platform dev us-east-1 DELETE_TERRAFORM_BACKEND
```

## 18. Deployment Verification Checklist

- [ ] `make prerequisites` passes.
- [ ] `repoURL` in `gitops/environments/dev/environment.json` points to your fork.
- [ ] `terraform/environments/dev.tfvars` exists and contains real values.
- [ ] `make bootstrap ENV=dev AWS_REGION=us-east-1 PROJECT=my-platform` wrote
      `bootstrap/backend-dev.hcl`.
- [ ] `make init ENV=dev`, `make validate ENV=dev`, `make plan ENV=dev`, and
      `make apply ENV=dev` completed.
- [ ] AWS Client VPN is connected when the EKS endpoint is private.
- [ ] `make kubeconfig ENV=dev` completed and `kubectl get nodes` returns Ready
      nodes.
- [ ] `make configure-app-secret ENV=dev` completed without printing secrets.
- [ ] `make build-app ENV=dev TAG=0.1.0` pushed an image, or the GitHub Actions
      build workflow pushed one.
- [ ] `make set-image-tag ENV=dev TAG=0.1.0` updated rendered GitOps files.
- [ ] `make deploy-argocd ENV=dev` installed ArgoCD.
- [ ] `make configure-gitops-values ENV=dev` and
      `make gitops-validate ENV=dev` completed.
- [ ] GitOps changes under `gitops/` were committed and pushed.
- [ ] The repository is public over HTTPS, or SSH access was registered with
      `make configure-argocd-repository ENV=dev SSH_KEY_FILE=...`.
- [ ] The hosted zone exists and the domain uses its name servers.
- [ ] `make apply-argocd-apps ENV=dev` applied the root Application.
- [ ] `make verify ENV=dev` passes.
- [ ] `/healthz` and `/readyz` return 200 through the ALB.
