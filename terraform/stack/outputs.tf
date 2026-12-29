output "eks_cluster_name" {
  value = module.eks.cluster_name
}

output "eks_cluster_endpoint" {
  value = module.eks.cluster_endpoint
}

output "rds_endpoint" {
  value     = module.rds.endpoint
  sensitive = true
}

output "ecr_repository_url" {
  value = module.eks.ecr_repository_url
}

output "app_secret_arn" {
  value = module.eks.app_secret_arn
}

output "rds_master_secret_arn" {
  description = "RDS-managed master password secret in Secrets Manager."
  value       = module.rds.master_user_secret_arn
}

output "eso_role_arn" {
  description = "Annotate the external-secrets ServiceAccount with this role ARN."
  value       = aws_iam_role.eso.arn
}

output "alb_controller_role_arn" {
  description = "Annotate the aws-load-balancer-controller ServiceAccount with this role ARN."
  value       = aws_iam_role.alb_controller.arn
}

output "vpc_id" {
  value = module.network.vpc_id
}

output "public_subnet_cidrs" {
  description = "Comma-separated. The ALB reaches the application from these subnets."
  value       = join(",", var.public_subnet_cidrs)
}

output "database_subnet_cidrs" {
  description = "Comma-separated. The application reaches RDS in these subnets."
  value       = join(",", var.database_subnet_cidrs)
}

output "karpenter_role_arn" {
  description = "Annotate the karpenter ServiceAccount with this role ARN."
  value       = aws_iam_role.karpenter.arn
}

output "node_role_name" {
  description = "IAM role of all nodes. Karpenter gives it to the nodes it creates."
  value       = module.eks.node_role_name
}

output "grafana_cloudwatch_role_arn" {
  description = "Annotate the Grafana ServiceAccount with this role ARN for CloudWatch."
  value       = aws_iam_role.grafana.arn
}

output "alertmanager_role_arn" {
  description = "Annotate the Alertmanager ServiceAccount with this role ARN for SNS."
  value       = aws_iam_role.alertmanager.arn
}

output "alerts_topic_arn" {
  description = "SNS topic for CloudWatch alarms and Alertmanager alerts."
  value       = module.observability.sns_topic_arn
}

output "aws_region" {
  description = "Region this environment is deployed in. Consumed by make kubeconfig and make configure-app-secret."
  value       = var.aws_region
}

output "deployment_role_arn" {
  description = "Role that created the EKS cluster and has access to its Kubernetes API. Consumed by make kubeconfig."
  value       = var.deployment_role_arn
}

output "kubernetes_version" {
  description = "EKS control plane version actually running."
  value       = module.eks.kubernetes_version
}

output "app_secret_name" {
  description = "Secrets Manager path of the application secret. Must match exampleApp.secretManagerPath in the GitOps environment config."
  value       = module.eks.app_secret_name
}

output "ecr_repository_name" {
  description = "ECR repository name for the application image."
  value       = module.eks.ecr_repository_name
}

output "rds_port" {
  value = module.rds.port
}

output "rds_db_name" {
  value = module.rds.db_name
}

output "rds_username" {
  value = module.rds.username
}

output "client_vpn_endpoint_id" {
  value = try(module.client_vpn[0].endpoint_id, null)
}

output "hosted_zone_name" {
  value = var.hosted_zone_name
}

output "hosted_zone_id" {
  description = "The only zone external-dns may change."
  value       = data.aws_route53_zone.this.zone_id
}

output "external_dns_role_arn" {
  description = "Annotate the external-dns ServiceAccount with this role ARN."
  value       = aws_iam_role.external_dns.arn
}

output "app_domain_name" {
  value = var.app_domain_name
}

output "app_url" {
  value = "https://${var.app_domain_name}"
}

output "app_certificate_arn" {
  description = "Validated ACM certificate for the ALB."
  value       = aws_acm_certificate_validation.app.certificate_arn
}
