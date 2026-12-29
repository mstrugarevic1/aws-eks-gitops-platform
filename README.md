# AWS EKS GitOps Platform — Multi-Environment

This repository deploys isolated `dev`, `staging`, and `production` AWS
environments using the same Terraform and GitOps architecture with
environment-specific configuration.

This is a personal learning and practice project provided as-is. Review
security, availability, and cost settings before using it outside disposable
environments.

Terraform provisions AWS infrastructure. ArgoCD manages Kubernetes add-ons and
workloads after each EKS cluster exists. The sample application exists only to
validate the platform end to end.

## Overview

Each environment has its own Terraform variables, Terraform backend, AWS
resources, GitOps environment config, and rendered ArgoCD Applications.

### Terraform

- VPC, public, private, and database subnets
- Routing and NAT
- EKS cluster and managed node groups
- AWS Client VPN
- RDS PostgreSQL
- ECR
- Secrets Manager entries
- ACM certificate and its Route 53 validation record
- IAM and IRSA roles
- CloudWatch alarms and dashboard
- SNS topic for alerts

### ArgoCD

- AWS Load Balancer Controller
- Karpenter
- External Secrets Operator
- external-dns
- metrics-server
- Reloader
- Grafana, VictoriaMetrics, Loki, and Grafana Alloy
- sample application

## Architecture

![AWS EKS GitOps platform architecture](docs/images/architecture.png)

## Environments

The environment list is defined in
`gitops/environments/environments.json`.

```text
dev
staging
production
```

Terraform examples live in `terraform/environments/`. GitOps environment config
lives in `gitops/environments/<env>/environment.json`.

## Deployment

Use [docs/deployment.md](docs/deployment.md) for the complete deployment guide:
prerequisites, required values, credentials, networking, commands, expected
flow, verification, and the relevant failure checks.

## Validation

```bash
make fmt-check
make check
make validate-offline
```

CI also renders all Helm charts and checks them with kubeconform, scans the
application image with Trivy, and runs TFLint, Checkov, Ruff, ShellCheck, Helm lint,
actionlint, markdownlint, and Gitleaks.

## Documentation

- [Deployment guide](docs/deployment.md): complete environment deployment path
- [Lessons learned](docs/lessons-learned.md): problems of the first deployment
- [Sample application](app/README.md)

## Cleanup

Destroy Kubernetes-managed resources before Terraform-managed AWS resources:

```bash
make destroy-gitops ENV=dev
make destroy ENV=dev
```

Destroy the Terraform backend only after the environment state is no longer
needed:

```bash
./bootstrap/destroy-bootstrap.sh my-platform dev us-east-1 DELETE_TERRAFORM_BACKEND
```

## Before Deployment

- Set your values in `terraform/environments/<env>.tfvars`. After the apply,
  `make configure-gitops-values` writes the ARNs, IDs and image repository into
  `environment.json`.
- In a fork, set `repoURL` in `environment.json`.
- Create the `production` Git branch or change the production GitOps
  `targetRevision` to an immutable release tag or commit SHA before applying it.
- Set `hosted_zone_name` and `app_domain_name` to a domain you own. The Route 53
  zone must already exist in the target account.
- Only `dev` was deployed to AWS, with Claude Code and a public EKS endpoint limited to
  one IP address. Client VPN, `staging`, `production`, image promotion and alert emails
  were not tested.

## Disclaimer

This repository is provided as-is. No guarantee is made regarding correctness,
security, availability, compatibility, cost, or operational outcome.
