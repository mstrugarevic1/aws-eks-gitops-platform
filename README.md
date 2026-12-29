# AWS EKS GitOps Platform

A personal practice project. It creates one environment, `dev`, on AWS: an EKS
cluster with a PostgreSQL database, monitoring and a small example application.

It was deployed to AWS with Claude Code. Alert emails were not tested.

## Architecture

![AWS EKS GitOps platform architecture](docs/images/architecture.png)

The diagram is older than the code. There is no Client VPN now: the EKS API is
public, but only for the addresses in `eks_public_access_cidrs`.

## How it works

- Terraform creates AWS. Plan runs on a pull request, apply after merge and approval.
- ArgoCD reads `gitops/` and installs everything in the cluster.
- A merge that changes `app/` builds the image and deploys it.
- Make commands are for the first setup, checks and destroy.

## Folders

| Folder | What is in it |
| --- | --- |
| `.github/` | Workflows for checks, Terraform and the application image |
| `app/` | Example application and its Dockerfile |
| `bootstrap/` | Scripts for the Terraform state bucket, and the ArgoCD Helm values |
| `docs/` | Deployment guide and diagram |
| `gitops/` | Everything ArgoCD installs in the cluster |
| `scripts/` | Scripts used by Make and the workflows |
| `terraform/` | AWS resources |
| `tests/` | Tests for the Python scripts |

## Start here

Follow the [deployment guide](docs/deployment.md).

It costs money while it runs. This project comes without any guarantee, so review the
settings before you use it for anything important.
