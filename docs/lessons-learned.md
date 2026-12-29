# Lessons Learned

The `dev` environment was deployed to AWS with Claude Code. These are the lessons that
are useful outside this project.

## Check What The AWS Account Already Has

An account can have only one GitHub OIDC provider, and another project had already
created it. Foundation now reads the existing provider instead of creating it, so
destroying this project does not break the other one.

## Read The Real OIDC Subject

GitHub Actions could not assume the AWS role. The role trusted `owner/name`, but GitHub
sent `owner@id/name@id`. Read the subject from the GitHub API before writing the trust
policy.

## Do Not Rely On Names Made By Helm

The chart named the service account `dev-external-secrets`, while the IAM role trusted
`external-secrets`. Rendering and CI passed, and it failed only in the cluster. Names
used by IAM are now set explicitly and covered by a test.

## Karpenter Does Not Help A DaemonSet On A Full Node

Every node has a pod limit: 17 on a `t3.medium`, 8 on a `c7a.medium`. One node was full,
so Alloy could not start there and its logs were missing. A new node does not fix that.
Alloy now has the priority `system-node-critical`.

## Password Rotation Is Not Free

After an RDS password rotation the application was unavailable for about two minutes,
until External Secrets and Reloader had updated the pods. This is accepted here. To
avoid it, the application must read the password from Secrets Manager itself.
