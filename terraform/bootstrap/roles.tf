# Roles that GitHub Actions uses to plan and apply terraform/platform.

# Plan runs on pull requests and on main, and can only read. GitHub gives no OIDC
# token to pull requests from forks.
data "aws_iam_policy_document" "terraform_plan_assume_role" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "repo:${var.github_repo}:pull_request",
        "repo:${var.github_repo}:ref:refs/heads/${var.github_branch}",
      ]
    }
  }
}

resource "aws_iam_role" "terraform_plan" {
  name               = var.plan_role_name
  assume_role_policy = data.aws_iam_policy_document.terraform_plan_assume_role.json
}

# Does not include reading secret values from Secrets Manager.
resource "aws_iam_role_policy_attachment" "terraform_plan" {
  role       = aws_iam_role.terraform_plan.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

# Apply runs only in the "<environment>-apply" GitHub Environment, which must
# require a reviewer. Operators in this account also assume the role, for local
# Terraform runs and for kubectl.
data "aws_iam_policy_document" "terraform_deploy_assume_role" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repo}:environment:${var.github_environment}-apply"]
    }
  }

  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }
}

resource "aws_iam_role" "terraform_deploy" {
  name               = var.deploy_role_name
  assume_role_policy = data.aws_iam_policy_document.terraform_deploy_assume_role.json

  # A deployment from zero takes about one hour.
  max_session_duration = 7200
}

resource "aws_iam_role_policy_attachment" "terraform_deploy" {
  role       = aws_iam_role.terraform_deploy.name
  policy_arn = "arn:aws:iam::aws:policy/PowerUserAccess"
}

# PowerUserAccess has no IAM access. The platform creates IAM roles named after its
# prefix, so writes are limited to those and cannot change the roles above.
# PowerUserAccess allows SSM sessions to every instance, so all others are denied.
data "aws_iam_policy_document" "terraform_deploy" {
  statement {
    sid       = "OnlySessionsToClusterNodes"
    effect    = "Deny"
    actions   = ["ssm:StartSession"]
    resources = ["arn:aws:ec2:*:*:instance/*"]

    condition {
      test     = "StringNotEquals"
      variable = "aws:ResourceTag/aws:eks:cluster-name"
      values   = [var.stack_name]
    }
  }

  statement {
    sid       = "ReadIam"
    actions   = ["iam:Get*", "iam:List*"]
    resources = ["*"]
  }

  statement {
    sid     = "ManageStackIam"
    actions = ["iam:*"]
    resources = [
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.stack_name}-*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/${var.stack_name}-*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:instance-profile/${var.stack_name}-*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/oidc.eks.*",
    ]
  }
}

resource "aws_iam_role_policy" "terraform_deploy" {
  name   = "platform"
  role   = aws_iam_role.terraform_deploy.id
  policy = data.aws_iam_policy_document.terraform_deploy.json
}
