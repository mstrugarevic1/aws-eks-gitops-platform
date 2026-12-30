output "eks_cluster_name" {
  value = module.eks.cluster_name
}

output "client_vpn_endpoint_id" {
  value = try(module.client_vpn[0].endpoint_id, null)
}

output "gitops_values" {
  description = "Helm values for gitops/platform. The Infrastructure workflow passes them to the root Application."
  value = {
    environment = var.environment

    aws = {
      region              = var.aws_region
      clusterName         = module.eks.cluster_name
      vpcId               = module.network.vpc_id
      nodeRoleName        = module.eks.node_role_name
      publicSubnetCidrs   = var.public_subnet_cidrs
      databaseSubnetCidrs = var.database_subnet_cidrs
      certificateArn      = aws_acm_certificate_validation.app.certificate_arn
      hostedZoneName      = var.hosted_zone_name
      hostedZoneId        = data.aws_route53_zone.this.zone_id
      alertEmails         = nonsensitive(var.alarm_email != "")
      alertsTopicArn      = module.observability.sns_topic_arn

      roles = {
        alertmanager              = aws_iam_role.alertmanager.arn
        awsLoadBalancerController = aws_iam_role.alb_controller.arn
        externalDns               = aws_iam_role.external_dns.arn
        externalSecrets           = aws_iam_role.eso.arn
        grafanaCloudWatch         = aws_iam_role.grafana.arn
        karpenter                 = aws_iam_role.karpenter.arn
      }
    }

    database = {
      secret = module.rds.master_user_secret_arn
      host   = module.rds.address
      port   = module.rds.port
      name   = module.rds.db_name
    }

    exampleApp = {
      host  = var.app_domain_name
      image = { repository = module.eks.ecr_repository_url }
    }
  }
}
