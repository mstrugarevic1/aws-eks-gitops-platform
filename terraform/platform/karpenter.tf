# AWS resources for Karpenter: the controller role, the interruption queue and the
# discovery tag on the node security group. Private subnets get the same tag in
# the network module. Karpenter nodes use the IAM role of the managed node group,
# which already has an access entry in the cluster.

data "aws_iam_policy_document" "karpenter_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:kube-system:karpenter"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "karpenter" {
  name               = "${local.name}-karpenter"
  assume_role_policy = data.aws_iam_policy_document.karpenter_assume.json
}

# Policies from the official CloudFormation template of this Karpenter version.
# Keep them aligned with the chart version in gitops/platform/templates/karpenter.yaml.
resource "aws_iam_policy" "karpenter" {
  for_each = toset(["nodes", "integration"])

  name = "${local.name}-karpenter-${each.key}"
  policy = templatefile("${path.module}/policies/karpenter-v1.15.5-${each.key}.json.tftpl", {
    account_id    = var.aws_account_id
    region        = var.aws_region
    cluster_name  = local.name
    node_role_arn = module.eks.node_role_arn
    queue_arn     = aws_sqs_queue.karpenter.arn
  })
}

resource "aws_iam_role_policy_attachment" "karpenter" {
  for_each = aws_iam_policy.karpenter

  role       = aws_iam_role.karpenter.name
  policy_arn = each.value.arn
}

resource "aws_ec2_tag" "karpenter_node_security_group" {
  resource_id = module.eks.cluster_security_group_id
  key         = "karpenter.sh/discovery"
  value       = local.name
}

# EC2 events reach Karpenter through this queue, so it drains a node before AWS
# takes it away.
resource "aws_sqs_queue" "karpenter" {
  name                      = local.name
  message_retention_seconds = 300
  sqs_managed_sse_enabled   = true
}

data "aws_iam_policy_document" "karpenter_queue" {
  statement {
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.karpenter.arn]

    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com", "sqs.amazonaws.com"]
    }
  }

  statement {
    sid       = "DenyHTTP"
    effect    = "Deny"
    actions   = ["sqs:*"]
    resources = [aws_sqs_queue.karpenter.arn]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "karpenter" {
  queue_url = aws_sqs_queue.karpenter.url
  policy    = data.aws_iam_policy_document.karpenter_queue.json
}

resource "aws_cloudwatch_event_rule" "karpenter" {
  for_each = {
    health               = { source = "aws.health", type = "AWS Health Event" }
    spot-interruption    = { source = "aws.ec2", type = "EC2 Spot Instance Interruption Warning" }
    rebalance            = { source = "aws.ec2", type = "EC2 Instance Rebalance Recommendation" }
    state-change         = { source = "aws.ec2", type = "EC2 Instance State-change Notification" }
    capacity-reservation = { source = "aws.ec2", type = "EC2 Capacity Reservation Instance Interruption Warning" }
  }

  name = "${local.name}-karpenter-${each.key}"
  event_pattern = jsonencode({
    source      = [each.value.source]
    detail-type = [each.value.type]
  })
}

resource "aws_cloudwatch_event_target" "karpenter" {
  for_each = aws_cloudwatch_event_rule.karpenter

  rule = each.value.name
  arn  = aws_sqs_queue.karpenter.arn
}
