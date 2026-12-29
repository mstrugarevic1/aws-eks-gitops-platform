locals {
  # Every AWS resource name in this environment derives from this prefix.
  name = "${var.project}-${var.environment}"

  # Secrets Manager path for the example application secret. The same value is
  # written into gitops/environments/<env>/environment.json as
  # exampleApp.secretManagerPath, so ExternalSecret and Terraform always agree.
  app_secret_name = "${var.project}/${var.environment}/example-app"

  # ECR repository for the example application image.
  ecr_repository_name = "${local.name}/example-app"
}

module "network" {
  source                  = "../modules/network"
  name                    = local.name
  vpc_cidr                = var.vpc_cidr
  azs                     = var.azs
  public_subnet_cidrs     = var.public_subnet_cidrs
  private_subnet_cidrs    = var.private_subnet_cidrs
  database_subnet_cidrs   = var.database_subnet_cidrs
  nat_gateway_strategy    = var.nat_gateway_strategy
  kubernetes_cluster_name = local.name
}

module "eks" {
  source                   = "../modules/eks"
  name                     = local.name
  kubernetes_version       = var.kubernetes_version
  private_subnet_ids       = module.network.private_subnet_ids
  node_instance_types      = var.node_instance_types
  node_desired_size        = var.node_desired_size
  node_min_size            = var.node_min_size
  node_max_size            = var.node_max_size
  endpoint_public_access   = var.eks_endpoint_public_access
  public_access_cidrs      = var.eks_public_access_cidrs
  ecr_repository_name      = local.ecr_repository_name
  ecr_force_delete         = var.ecr_force_delete
  app_secret_name          = local.app_secret_name
  app_secret_recovery_days = var.app_secret_recovery_days
  admin_role_arns          = var.cluster_admin_role_arns
  viewer_role_arns         = var.cluster_viewer_role_arns
  addon_versions           = var.eks_addon_versions
}

check "kube_proxy_version" {
  assert {
    condition     = startswith(var.eks_addon_versions.kube_proxy, "v${var.kubernetes_version}.")
    error_message = "eks_addon_versions.kube_proxy must match kubernetes_version."
  }
}

check "eks_public_access_cidrs" {
  assert {
    condition     = !var.eks_endpoint_public_access || length(nonsensitive(var.eks_public_access_cidrs)) > 0
    error_message = "eks_public_access_cidrs must contain at least one CIDR when eks_endpoint_public_access is true."
  }
}

module "client_vpn" {
  count  = var.client_vpn.enabled ? 1 : 0
  source = "../modules/client-vpn"

  name                       = local.name
  vpc_id                     = module.network.vpc_id
  vpc_cidr                   = var.vpc_cidr
  subnet_ids                 = module.network.private_subnet_ids
  client_cidr_block          = var.client_vpn.client_cidr_block
  server_certificate_arn     = var.client_vpn.server_certificate_arn
  root_certificate_chain_arn = var.client_vpn.root_certificate_chain_arn
  split_tunnel               = var.client_vpn.split_tunnel
  dns_servers                = var.client_vpn.dns_servers
  connection_logging         = var.client_vpn_connection_logging
}

# RDS generates and stores the master password in Secrets Manager, so no
# password is passed in or kept in Terraform state. External Secrets reads it
# directly from that managed secret. The application secret is created empty here
# and filled by `make configure-app-secret ENV=<env>`.

module "rds" {
  source                      = "../modules/rds"
  name                        = local.name
  vpc_id                      = module.network.vpc_id
  database_subnet_ids         = module.network.database_subnet_ids
  allowed_security_group_ids  = concat([module.eks.cluster_security_group_id], var.client_vpn.enabled ? [module.client_vpn[0].security_group_id] : [])
  db_name                     = var.rds_db_name
  instance_class              = var.rds_instance_class
  allocated_storage           = var.rds_allocated_storage
  backup_retention_days       = var.rds_backup_retention_days
  db_username                 = var.rds_username
  manage_master_user_password = true
  multi_az                    = var.rds_multi_az
  deletion_protection         = var.rds_deletion_protection
  skip_final_snapshot         = var.rds_skip_final_snapshot
}

resource "aws_security_group_rule" "client_vpn_to_eks_api" {
  count = var.client_vpn.enabled ? 1 : 0

  type                     = "ingress"
  security_group_id        = module.eks.cluster_security_group_id
  source_security_group_id = module.client_vpn[0].security_group_id
  from_port                = 443
  to_port                  = 443
  protocol                 = "tcp"
  description              = "Client VPN access to the private EKS API"
}

# IRSA role for the External Secrets Operator to read the app secret and the
# RDS-managed master password.
data "aws_iam_policy_document" "eso_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:external-secrets:external-secrets"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "eso" {
  name               = "${local.name}-external-secrets"
  assume_role_policy = data.aws_iam_policy_document.eso_assume.json
}

data "aws_iam_policy_document" "eso" {
  statement {
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
    resources = [module.eks.app_secret_arn, module.rds.master_user_secret_arn]
  }
}

resource "aws_iam_role_policy" "eso" {
  name   = "read-app-secret"
  role   = aws_iam_role.eso.id
  policy = data.aws_iam_policy_document.eso.json
}

resource "aws_iam_policy" "alb_controller" {
  name = "${local.name}-alb-controller"
  # Keep this policy aligned with the AWS Load Balancer Controller chart version
  # in gitops/base/components.json.
  policy = file("${path.module}/policies/aws-load-balancer-controller-v3.4.2.json")
}

data "aws_iam_policy_document" "alb_controller_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:kube-system:aws-load-balancer-controller"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "alb_controller" {
  name               = "${local.name}-alb-controller"
  assume_role_policy = data.aws_iam_policy_document.alb_controller_assume.json
}

resource "aws_iam_role_policy_attachment" "alb_controller" {
  role       = aws_iam_role.alb_controller.name
  policy_arn = aws_iam_policy.alb_controller.arn
}

# IRSA role for the Cluster Autoscaler. EKS managed node groups auto-tag their
# ASG for autodiscovery, so no extra ASG tagging is needed.
data "aws_iam_policy_document" "cluster_autoscaler_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:kube-system:cluster-autoscaler"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "cluster_autoscaler" {
  name               = "${local.name}-cluster-autoscaler"
  assume_role_policy = data.aws_iam_policy_document.cluster_autoscaler_assume.json
}

data "aws_iam_policy_document" "cluster_autoscaler" {
  statement {
    sid    = "Read"
    effect = "Allow"
    actions = [
      "autoscaling:DescribeAutoScalingGroups",
      "autoscaling:DescribeAutoScalingInstances",
      "autoscaling:DescribeLaunchConfigurations",
      "autoscaling:DescribeScalingActivities",
      "autoscaling:DescribeTags",
      "ec2:DescribeImages",
      "ec2:DescribeInstanceTypes",
      "ec2:DescribeLaunchTemplateVersions",
      "ec2:GetInstanceTypesFromInstanceRequirements",
      "eks:DescribeNodegroup",
    ]
    resources = ["*"]
  }

  statement {
    sid    = "Write"
    effect = "Allow"
    actions = [
      "autoscaling:SetDesiredCapacity",
      "autoscaling:TerminateInstanceInAutoScalingGroup",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/k8s.io/cluster-autoscaler/${local.name}"
      values   = ["owned"]
    }
  }
}

resource "aws_iam_role_policy" "cluster_autoscaler" {
  name   = "cluster-autoscaler"
  role   = aws_iam_role.cluster_autoscaler.id
  policy = data.aws_iam_policy_document.cluster_autoscaler.json
}

# IRSA role for Grafana to read RDS (and other) metrics from CloudWatch.
data "aws_iam_policy_document" "grafana_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:observability:grafana-cloudwatch"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "grafana" {
  name               = "${local.name}-grafana-cloudwatch"
  assume_role_policy = data.aws_iam_policy_document.grafana_assume.json
}

data "aws_iam_policy_document" "grafana" {
  statement {
    actions = [
      "cloudwatch:GetMetricData",
      "cloudwatch:GetMetricStatistics",
      "cloudwatch:ListMetrics",
      "cloudwatch:DescribeAlarmsForMetric",
      "cloudwatch:GetMetricWidgetImage",
      "tag:GetResources",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "grafana" {
  name   = "cloudwatch-read"
  role   = aws_iam_role.grafana.id
  policy = data.aws_iam_policy_document.grafana.json
}

# IRSA role for Alertmanager to publish to the alerts SNS topic.
data "aws_iam_policy_document" "alertmanager_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:observability:vmalertmanager-vm-stack"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "alertmanager" {
  name               = "${local.name}-alertmanager"
  assume_role_policy = data.aws_iam_policy_document.alertmanager_assume.json
}

data "aws_iam_policy_document" "alertmanager" {
  statement {
    actions   = ["sns:Publish"]
    resources = [module.observability.sns_topic_arn]
  }
}

resource "aws_iam_role_policy" "alertmanager" {
  name   = "publish-alerts"
  role   = aws_iam_role.alertmanager.id
  policy = data.aws_iam_policy_document.alertmanager.json
}

# EBS CSI driver so PersistentVolumeClaims (observability storage) can provision
# EBS volumes. Recent EKS versions do not ship it by default.
data "aws_iam_policy_document" "ebs_csi_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:kube-system:ebs-csi-controller-sa"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ebs_csi" {
  name               = "${local.name}-ebs-csi"
  assume_role_policy = data.aws_iam_policy_document.ebs_csi_assume.json
}

resource "aws_iam_role_policy_attachment" "ebs_csi" {
  role       = aws_iam_role.ebs_csi.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}

resource "aws_eks_addon" "ebs_csi" {
  cluster_name             = module.eks.cluster_name
  addon_name               = "aws-ebs-csi-driver"
  service_account_role_arn = aws_iam_role.ebs_csi.arn

  # New EKS clusters have no default StorageClass, and the Loki and
  # VictoriaMetrics PVCs do not set one.
  configuration_values = jsonencode({ defaultStorageClass = { enabled = true } })

  # The add-on needs nodes to run on, so wait for the node group.
  depends_on = [module.eks]
}

module "observability" {
  source           = "../modules/observability"
  name             = local.name
  eks_cluster_name = module.eks.cluster_name
  rds_identifier   = local.name
  alarm_email      = var.alarm_email
}
