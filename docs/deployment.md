# Deployment Guide

- [Run on kind](#run-on-kind): on your computer, free
- [Set up AWS](#set-up-aws): once per account
- [Daily work](#daily-work)
- [VPN access](#vpn-access)
- [Destroy](#destroy)

## Run on kind

You need Docker with about 8 GB of memory, `kind`, `kubectl`, `helm` and `yq`.

1. Create the cluster and load the image.

   ```bash
   kind create cluster --image kindest/node:v1.35.8
   IMAGE="example-app:$(yq .exampleApp.image.tag gitops/platform/values.yaml)"
   docker build -t "$IMAGE" app
   kind load docker-image "$IMAGE"
   ```

2. Start PostgreSQL. It takes the place of RDS.

   ```bash
   kubectl create namespace postgres
   kubectl -n postgres create secret generic postgres \
     --from-literal=username=app --from-literal=password="$(openssl rand -hex 16)"
   kubectl apply -f gitops/kind/postgres.yaml
   ```

3. Install ArgoCD and let it install the rest from `main` on GitHub.

   ```bash
   helm upgrade --install argocd argo-cd --repo https://argoproj.github.io/argo-helm \
     --version 10.1.4 --namespace argocd --create-namespace \
     --values gitops/argocd-values.yaml --wait
   yq '.spec.source.helm.valuesObject = load("gitops/kind/values.yaml")' gitops/root.yaml |
     kubectl apply -f -
   ```

4. Wait until all Applications are `Healthy`: `kubectl -n argocd get applications --watch`
5. Open `http://localhost:8000`:
   `kubectl -n example-app port-forward service/kind-example-app-example-app 8000:80`
6. Delete the cluster at the end: `kind delete cluster`

## Set up AWS

- Warning: EKS, RDS, NAT, the load balancer and Client VPN cost money while they run.
- Warning: do not use the AWS root user.

You need `aws`, `terraform` and `gh`, admin access to the account, and a public Route 53
zone for your domain in it.

1. Fork and clone the repository, and set `repoURL` in `gitops/root.yaml` to your fork.
2. Create the state bucket and the IAM roles. If the first command lists
   `token.actions.githubusercontent.com`, add `-var create_github_oidc_provider=false`.

   ```bash
   aws iam list-open-id-connect-providers
   GITHUB_REPO="$(gh api 'repos/{owner}/{repo}/actions/oidc/customization/sub' \
     --jq '.sub_claim_prefix | ltrimstr("repo:")')"
   terraform -chdir=terraform/bootstrap init
   terraform -chdir=terraform/bootstrap apply -var github_repo="$GITHUB_REPO"
   ```

   Keep `terraform/bootstrap/dev.tfstate`. It is only on your computer.

3. Create the certificates for the VPN outside this repository, and import them.

   ```bash
   git clone https://github.com/OpenVPN/easy-rsa.git ~/easy-rsa && cd ~/easy-rsa/easyrsa3
   ./easyrsa init-pki
   ./easyrsa build-ca nopass
   ./easyrsa --san=DNS:server build-server-full server nopass
   ./easyrsa build-client-full client nopass
   aws acm import-certificate --certificate fileb://pki/issued/server.crt \
     --private-key fileb://pki/private/server.key --certificate-chain fileb://pki/ca.crt
   ```

4. Copy the example and fill in the account ID, the deployment role, the certificate (the
   same ARN for both VPN settings) and your domain.

   ```bash
   cp terraform/platform/dev.tfvars.example terraform/platform/dev.tfvars
   ```

5. In the GitHub settings, create the environments `dev` and `dev-apply`. Then set the
   values, with the outputs of step 2.

   ```bash
   gh variable set AWS_REGION --body us-east-1
   gh variable set TF_STATE_BUCKET --body "<state_bucket>"
   gh variable set TF_PLAN_ROLE_ARN --body "<terraform_plan_role_arn>"
   gh variable set TF_DEPLOY_ROLE_ARN --body "<terraform_deploy_role_arn>"
   gh variable set AWS_ECR_PUSH_ROLE_ARN --env dev --body "<ecr_push_role_arn>"
   gh variable set ECR_REPOSITORY_NAME --env dev --body my-platform-dev/example-app
   gh secret set TFVARS < terraform/platform/dev.tfvars
   ```

6. Start the deployment: `gh workflow run infrastructure.yml`

## Daily work

- Application: change `app/` and merge. The new version is deployed without other steps.
- Cluster: change `gitops/` and merge. ArgoCD applies it.
- AWS: change `terraform/`, read the plan in the pull request, merge, and run
  `gh workflow run infrastructure.yml`.
- After a change in `dev.tfvars`: `gh secret set TFVARS < terraform/platform/dev.tfvars`
- Alert emails: set `alarm_email` in `dev.tfvars`, deploy, and confirm the email from AWS.
  Never commit the address.

## VPN access

1. Export the profile, and add the client certificate from the setup.

   ```bash
   aws ec2 describe-client-vpn-endpoints --query 'ClientVpnEndpoints[].ClientVpnEndpointId'
   aws ec2 export-client-vpn-client-configuration --client-vpn-endpoint-id "<id>" \
     --output text > ~/client-vpn.ovpn
   echo "cert $HOME/easy-rsa/easyrsa3/pki/issued/client.crt" >> ~/client-vpn.ovpn
   echo "key $HOME/easy-rsa/easyrsa3/pki/private/client.key" >> ~/client-vpn.ovpn
   ```

2. Open the profile in the AWS VPN Client and connect.
3. Connect `kubectl`: `aws eks update-kubeconfig --name my-platform-dev --role-arn "<terraform_deploy_role_arn>"`
4. Print the Grafana password, then open `http://localhost:3000` as `admin`.

   ```bash
   kubectl -n observability get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 --decode
   kubectl -n observability port-forward service/dev-observability-vm-stack-grafana 3000:80
   ```

## Destroy

- Warning: this deletes the database, all messages, logs and metrics.
- Warning: do not run `terraform destroy` yourself. The workflow first removes the load
  balancer, the volumes and the nodes that Terraform does not know.

1. Run `gh workflow run destroy.yml -f confirm=my-platform-dev`. If it fails, fix the
   cause and run it again.
2. Only if you will not deploy again, delete the state bucket and the roles:
   `terraform -chdir=terraform/bootstrap destroy`
3. Delete the imported certificate in ACM. The Route 53 zone stays.
