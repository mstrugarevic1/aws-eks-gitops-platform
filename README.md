# AWS EKS GitOps Platform

A personal practice project. It builds one environment, `dev`, on AWS: an EKS cluster
with a PostgreSQL database, monitoring and a small application. The application is a
message wall: write a message, and everybody sees it.

The same setup also runs on your computer with [kind](https://kind.sigs.k8s.io/), without
AWS.

## Architecture

![AWS EKS GitOps platform architecture](docs/images/architecture.png)

The diagram is older than the code and will be replaced.

## How it works

1. Terraform creates AWS: network, EKS, RDS, image registry, IAM roles, DNS records and
   the VPN.
2. The Infrastructure workflow installs ArgoCD and gives it the values from Terraform.
   They are not in Git.
3. ArgoCD installs everything in `gitops/` in a fixed order, and keeps the cluster the
   same as Git.
4. A merge that changes `app/` tests and builds a new image and writes its tag to Git.
   ArgoCD deploys it.
5. External Secrets copies the database password from AWS into the cluster. When it
   changes, Reloader restarts the application.

The Kubernetes API is private. People reach it through Client VPN, and GitHub Actions
through an SSM session.

## What is in the cluster

| Component | What it does |
| --- | --- |
| Karpenter | Adds and removes nodes |
| AWS Load Balancer Controller | Creates the load balancer with HTTPS |
| external-dns | Creates the DNS record |
| External Secrets, Reloader | Bring the database password to the application |
| metrics-server | CPU numbers for autoscaling |
| VictoriaMetrics, Loki, Alloy, Grafana | Metrics, logs, alerts and dashboards |
| example-app | The message wall |

## Folders

| Folder | What is in it |
| --- | --- |
| `.github/` | Workflows: Checks, Infrastructure, Application, Destroy |
| `app/` | The application, its Dockerfile and tests |
| `docs/` | Deployment guide and diagram |
| `gitops/` | Everything ArgoCD installs |
| `terraform/bootstrap/` | Run once per AWS account: state bucket, GitHub access, IAM roles |
| `terraform/platform/` | The AWS infrastructure |
| `terraform/modules/` | Parts used by `terraform/platform/` |

In `gitops/`, `root.yaml` starts everything, `platform/` has one file per component, and
`values/` has the longer settings. To turn a component off, set `enabled: false` in
`gitops/platform/values.yaml`.

## Start here

Follow the [deployment guide](docs/deployment.md).

AWS costs money while it runs. This project comes without any guarantee, so review the
settings before you use it for anything important.
