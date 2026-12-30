# HTTPS for the application, and access for external-dns. The hosted zone is
# not managed here: it is only read, and records are added to it.
data "aws_route53_zone" "this" {
  name         = var.hosted_zone_name
  private_zone = false
}

resource "aws_acm_certificate" "app" {
  domain_name       = var.app_domain_name
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true

    precondition {
      condition     = endswith(var.app_domain_name, ".${var.hosted_zone_name}")
      error_message = "app_domain_name must be inside hosted_zone_name."
    }
  }
}

locals {
  # One domain name per certificate, so there is exactly one validation record.
  app_certificate_validation = tolist(aws_acm_certificate.app.domain_validation_options)[0]
}

resource "aws_route53_record" "app_certificate_validation" {
  zone_id = data.aws_route53_zone.this.zone_id
  name    = local.app_certificate_validation.resource_record_name
  type    = local.app_certificate_validation.resource_record_type
  records = [local.app_certificate_validation.resource_record_value]
  ttl     = 300
}

resource "aws_acm_certificate_validation" "app" {
  certificate_arn         = aws_acm_certificate.app.arn
  validation_record_fqdns = [aws_route53_record.app_certificate_validation.fqdn]
}

data "aws_iam_policy_document" "external_dns_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:sub"
      values   = ["system:serviceaccount:kube-system:external-dns"]
    }

    condition {
      test     = "StringEquals"
      variable = "${module.eks.oidc_provider_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "external_dns" {
  name               = "${local.name}-external-dns"
  assume_role_policy = data.aws_iam_policy_document.external_dns_assume.json
}

data "aws_iam_policy_document" "external_dns" {
  statement {
    actions   = ["route53:ChangeResourceRecordSets", "route53:ListResourceRecordSets", "route53:ListTagsForResource"]
    resources = [data.aws_route53_zone.this.arn]
  }

  # Listing zones cannot be limited to one zone.
  statement {
    actions   = ["route53:ListHostedZones"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "external_dns" {
  name   = "change-records"
  role   = aws_iam_role.external_dns.id
  policy = data.aws_iam_policy_document.external_dns.json
}
