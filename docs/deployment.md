# Deployment Guide

- Warning: it costs money while it runs.
- Warning: do not use the AWS root user.

## First setup

1. Fork and clone this repository, and set `repoURL` in
   `gitops/environments/dev/environment.json` to your fork.
2. Log in to AWS as an admin and check the tools: `make prerequisites`
3. Check that this AWS account has a public hosted zone for your domain, and see if it
   already has a GitHub OIDC provider.

   ```bash
   aws route53 list-hosted-zones-by-name --dns-name example.com
   aws iam list-open-id-connect-providers
   ```

4. Create the IAM roles, and add `-var create_github_oidc_provider=false` if step 3
   listed `token.actions.githubusercontent.com`.

   ```bash
   GITHUB_REPO="$(gh api 'repos/{owner}/{repo}/actions/oidc/customization/sub' \
     --jq '.sub_claim_prefix | ltrimstr("repo:")')"
   terraform -chdir=terraform/foundation init
   terraform -chdir=terraform/foundation apply -state=dev.tfstate -var github_repo="$GITHUB_REPO"
   ```

5. Create `dev.tfvars` and set `aws_account_id`, `deployment_role_arn` (output
   `terraform_deploy_role_arn` of step 4), `eks_public_access_cidrs` (your public IP),
   `hosted_zone_name` and `app_domain_name`.

   ```bash
   cp terraform/environments/dev.tfvars.example terraform/environments/dev.tfvars
   ```

6. Create the AWS resources.

   ```bash
   make bootstrap
   make init
   make plan
   make apply
   ```

7. Connect `kubectl` and fill the application secret.

   ```bash
   make kubeconfig
   make configure-app-secret
   ```

8. Start Docker, then build and push the first image.

   ```bash
   make build-app TAG=0.1.0
   make set-image-tag TAG=0.1.0
   ```

9. Write the Terraform outputs to `gitops/` and push them to `main`.

   ```bash
   make configure-gitops-values
   make gitops-validate
   git add gitops/
   git commit -m "Configure dev"
   git push
   ```

10. Install ArgoCD: `make deploy-argocd`
11. Only for a private repository with an SSH `repoURL`, give ArgoCD a deploy key:
    `make configure-argocd-repository SSH_KEY_FILE=~/.ssh/argocd_deploy_key`
12. Let ArgoCD install everything: `make apply-argocd-apps`
13. In the GitHub settings, create the environments `dev` and `dev-apply`, and add
    yourself as a required reviewer of `dev-apply`.
14. Give GitHub Actions the role ARNs from the outputs of step 4.

    ```bash
    gh variable set AWS_ECR_PUSH_ROLE_ARN --env dev --body "<ecr_push_role_arn>"
    gh variable set AWS_REGION --env dev --body us-east-1
    gh variable set ECR_REPOSITORY_NAME --env dev --body my-platform-dev/example-app
    gh variable set TF_PLAN_ROLE_ARN_DEV --body "<terraform_plan_role_arn>"
    gh variable set TF_DEPLOY_ROLE_ARN_DEV --body "<terraform_deploy_role_arn>"
    gh secret set TFVARS_DEV < terraform/environments/dev.tfvars
    ```

## Daily work

- Application: change `app/` and merge a pull request.
- AWS: change `terraform/`, merge a pull request and approve the apply in GitHub.
- Cluster: change `gitops/`, run `make gitops-render` and `make check`, and merge a pull request.
- After a change in `dev.tfvars`, update the GitHub secret:
  `gh secret set TFVARS_DEV < terraform/environments/dev.tfvars`
- Alert emails (not tested): set `alarm_email` in `dev.tfvars` and `alerts.email` in
  `environment.json`, and never commit the address.

## Verify

1. Check everything: `make verify`
2. Call the application.

   ```bash
   curl -i "https://$(jq -r .exampleApp.host gitops/environments/dev/environment.json)/readyz"
   ```

3. Print the ArgoCD password, then open `https://localhost:8080` as `admin`.

   ```bash
   kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 --decode
   kubectl -n argocd port-forward svc/argocd-server 8080:443
   ```

4. Print the Grafana password, then open `http://localhost:3000` as `admin`.

   ```bash
   kubectl -n observability get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 --decode
   kubectl -n observability port-forward svc/dev-observability-vm-stack-grafana 3000:80
   ```

## Destroy

- Warning: run `make destroy-gitops` before `make destroy`.
- Warning: deleting the PVCs deletes all logs and metrics.

1. Turn off the GitHub workflows.

   ```bash
   gh variable delete TF_PLAN_ROLE_ARN_DEV
   gh variable delete TF_DEPLOY_ROLE_ARN_DEV
   gh variable delete AWS_ECR_PUSH_ROLE_ARN --env dev
   gh secret delete TFVARS_DEV
   ```

2. Delete everything ArgoCD installed: `make destroy-gitops`
3. If step 2 stops because PVCs remain, delete them: `kubectl -n observability delete pvc --all`
4. Wait until `kubectl get pv` shows no volumes, then run `make destroy-gitops` again.
5. Delete the AWS resources: `make destroy`
6. Check that no load balancer, instance or volume of this project is left.

   ```bash
   aws elbv2 describe-load-balancers --query 'LoadBalancers[].LoadBalancerName'
   aws ec2 describe-instances --query 'Reservations[].Instances[].[InstanceId,State.Name]'
   aws ec2 describe-volumes --query 'Volumes[].[VolumeId,State,Size]'
   ```

7. Only if you will not deploy again, delete the Terraform state:
   `./bootstrap/destroy-bootstrap.sh my-platform dev us-east-1 DELETE_TERRAFORM_BACKEND`
