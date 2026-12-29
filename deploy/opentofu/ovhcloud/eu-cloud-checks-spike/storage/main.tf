# SPDX-License-Identifier: MPL-2.0
# Buckets and S3 users of the EU cloud spike (#619).
# The owner user empties the buckets. Every other user is limited to one bucket and owns none.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  prefix  = "platform-eu-cloud-spike"
  buckets = { for name in ["data", "proxy", "logs-plain", "logs-locked"] : name => "${local.prefix}-${random_id.suffix.hex}-${name}" }
  arns    = { for name, bucket in local.buckets : name => "arn:aws:s3:::${bucket}" }

  from_allowed_cidrs = { IpAddress = { "aws:SourceIp" = var.allowed_cidrs } }
  bronze_only        = { StringLike = { "s3:prefix" = ["bronze/", "bronze/*"] } }

  # OVHcloud refuses a policy that names a separate action for object versions. s3:DeleteObject covers a version.
  policies = merge(
    {
      owner = [
        {
          Sid      = "DataFromAllowedAddresses"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
          Resource = [local.arns["data"], "${local.arns["data"]}/*"]
          # An implicit refusal needs a policy that allows these actions nowhere else.
          Condition = local.from_allowed_cidrs
        },
        {
          Sid      = "OtherBuckets"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
          Resource = flatten([for name, arn in local.arns : [arn, "${arn}/*"] if name != "data"])
        },
        {
          Sid    = "ManageAndEmptyAllBuckets"
          Effect = "Allow"
          Action = [
            "s3:DeleteObject",
            "s3:GetBucketLocation",
            "s3:ListMultipartUploadParts",
            "s3:ListBucketMultipartUploads",
            "s3:AbortMultipartUpload",
            "s3:ListBucketVersions",
            "s3:PutBucketLogging",
            "s3:GetBucketLogging",
            "s3:PutBucketAcl",
            "s3:GetBucketAcl",
            "s3:PutEncryptionConfiguration",
            "s3:GetEncryptionConfiguration",
            "s3:BypassGovernanceRetention",
          ]
          Resource = flatten([for arn in values(local.arns) : [arn, "${arn}/*"]])
        },
      ]
      reader_a = [
        {
          Sid       = "BronzeObjects"
          Effect    = "Allow"
          Action    = ["s3:GetObject", "s3:PutObject"]
          Resource  = ["${local.arns["data"]}/bronze/*"]
          Condition = local.from_allowed_cidrs
        },
        {
          Sid       = "BronzeList"
          Effect    = "Allow"
          Action    = ["s3:ListBucket"]
          Resource  = [local.arns["data"]]
          Condition = merge(local.bronze_only, local.from_allowed_cidrs)
        },
      ]
      reader_b = [
        {
          Sid      = "BronzeObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject"]
          Resource = ["${local.arns["data"]}/bronze/*"]
        },
        {
          Sid       = "BronzeList"
          Effect    = "Allow"
          Action    = ["s3:ListBucket"]
          Resource  = [local.arns["data"]]
          Condition = local.bronze_only
        },
      ]
    },
    {
      for generation in toset(var.proxy_generations) : "proxy_${generation}" => [{
        Sid    = "ProxyBucketOnly"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:ListBucket",
          "s3:GetBucketLocation",
          "s3:ListMultipartUploadParts",
          "s3:ListBucketMultipartUploads",
          "s3:AbortMultipartUpload",
        ]
        Resource = [local.arns["proxy"], "${local.arns["proxy"]}/*"]
      }]
    },
  )
}

resource "ovh_cloud_project_user" "owner" {
  service_name = var.service_name
  description  = "${local.prefix} owner"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "owner" {
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.owner.id
}

resource "ovh_cloud_project_user_s3_policy" "owner" {
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.owner.id
  policy       = jsonencode({ Statement = local.policies["owner"] })
}

resource "ovh_cloud_storage_object_bucket" "this" {
  for_each = local.buckets

  service_name  = var.service_name
  name          = each.value
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.owner.id

  versioning = each.key == "logs-locked" ? { status = "ENABLED" } : null
  object_lock = each.key == "logs-locked" ? {
    mode           = "GOVERNANCE"
    retention_days = 1
  } : null

  # Destroy removes the key and the rights of the owner after the last bucket, so a next round can still empty them.
  depends_on = [
    ovh_cloud_project_user_s3_credential.owner,
    ovh_cloud_project_user_s3_policy.owner,
  ]
}

locals {
  tenants = toset(concat(
    ["reader_a", "reader_b"],
    [for generation in var.proxy_generations : "proxy_${generation}"],
  ))
}

resource "ovh_cloud_project_user" "tenant" {
  for_each = local.tenants

  service_name = var.service_name
  description  = "${local.prefix} ${each.key}"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "tenant" {
  for_each = local.tenants

  service_name = var.service_name
  user_id      = ovh_cloud_project_user.tenant[each.key].id
}

resource "ovh_cloud_project_user_s3_policy" "tenant" {
  for_each = local.tenants

  service_name = var.service_name
  user_id      = ovh_cloud_project_user.tenant[each.key].id
  policy       = jsonencode({ Statement = local.policies[each.key] })
}
