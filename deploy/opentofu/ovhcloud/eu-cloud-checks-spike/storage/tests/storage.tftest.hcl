mock_provider "ovh" {}
mock_provider "random" {
  mock_resource "random_id" {
    defaults = {
      hex = "0a1b2c3d"
    }
  }
}

variables {
  service_name  = "project"
  allowed_cidrs = ["192.0.2.10/32"]
}

run "buckets" {
  assert {
    condition = toset(values(ovh_cloud_storage_object_bucket.this)[*].name) == toset([
      "platform-eu-cloud-spike-0a1b2c3d-data",
      "platform-eu-cloud-spike-0a1b2c3d-proxy",
      "platform-eu-cloud-spike-0a1b2c3d-logs-plain",
      "platform-eu-cloud-spike-0a1b2c3d-logs-locked",
    ])
    error_message = "The spike has four buckets with its own prefix."
  }

  assert {
    condition     = alltrue([for bucket in ovh_cloud_storage_object_bucket.this : bucket.region == "RBX"])
    error_message = "The buckets are in RBX."
  }

  assert {
    condition = (
      ovh_cloud_storage_object_bucket.this["logs-locked"].versioning.status == "ENABLED" &&
      ovh_cloud_storage_object_bucket.this["logs-locked"].object_lock.mode == "GOVERNANCE" &&
      ovh_cloud_storage_object_bucket.this["logs-locked"].object_lock.retention_days == 1
    )
    error_message = "logs-locked has versioning and a governance lock of one day."
  }

  assert {
    condition = alltrue([
      for name in ["data", "proxy", "logs-plain"] :
      ovh_cloud_storage_object_bucket.this[name].versioning == null && ovh_cloud_storage_object_bucket.this[name].object_lock == null
    ])
    error_message = "Only logs-locked has versioning and a lock."
  }
}

run "policies" {
  assert {
    condition = alltrue([
      for statement in jsondecode(ovh_cloud_project_user_s3_policy.owner.policy).Statement :
      try(statement.Condition.IpAddress["aws:SourceIp"] == ["192.0.2.10/32"], false)
      if length(setintersection(statement.Action, ["s3:GetObject", "s3:PutObject", "s3:ListBucket"])) > 0
      && anytrue([for arn in statement.Resource : startswith(arn, "arn:aws:s3:::platform-eu-cloud-spike-0a1b2c3d-data")])
    ])
    error_message = "The owner may get, put and list data only from allowed_cidrs."
  }

  # The actions of runner storage empty: list versions, delete a version with the bypass and abort an upload.
  assert {
    condition = alltrue([
      for name in ["data", "proxy", "logs-plain", "logs-locked"] : alltrue([
        for action in ["s3:ListBucketVersions", "s3:DeleteObject", "s3:BypassGovernanceRetention", "s3:ListBucketMultipartUploads", "s3:AbortMultipartUpload"] : anytrue([
          for statement in jsondecode(ovh_cloud_project_user_s3_policy.owner.policy).Statement :
          !can(statement.Condition) && contains(statement.Action, action)
          && contains(statement.Resource, "arn:aws:s3:::platform-eu-cloud-spike-0a1b2c3d-${name}")
          && contains(statement.Resource, "arn:aws:s3:::platform-eu-cloud-spike-0a1b2c3d-${name}/*")
        ])
      ])
    ])
    error_message = "The owner can empty every bucket from every address."
  }

  assert {
    condition = alltrue([
      for statement in jsondecode(ovh_cloud_project_user_s3_policy.tenant["reader_a"].policy).Statement :
      try(statement.Condition.IpAddress["aws:SourceIp"] == ["192.0.2.10/32"], false)
    ])
    error_message = "reader_a works only from allowed_cidrs."
  }

  assert {
    condition     = !strcontains(ovh_cloud_project_user_s3_policy.tenant["reader_b"].policy, "aws:SourceIp")
    error_message = "reader_b has no address condition."
  }

  assert {
    condition = alltrue(flatten([
      for name in ["reader_a", "reader_b"] : [
        for statement in jsondecode(ovh_cloud_project_user_s3_policy.tenant[name].policy).Statement :
        statement.Resource == ["arn:aws:s3:::platform-eu-cloud-spike-0a1b2c3d-data/bronze/*"] ||
        (statement.Action == ["s3:ListBucket"] && try(statement.Condition.StringLike["s3:prefix"] == ["bronze/", "bronze/*"], false))
      ]
    ]))
    error_message = "Both readers reach only bronze."
  }

  assert {
    condition = alltrue(flatten([
      for statement in jsondecode(ovh_cloud_project_user_s3_policy.tenant["proxy_1"].policy).Statement : [
        for arn in statement.Resource : startswith(arn, "arn:aws:s3:::platform-eu-cloud-spike-0a1b2c3d-proxy")
      ]
    ]))
    error_message = "The proxy reaches only its own bucket."
  }
}

run "two_proxy_generations" {
  variables {
    proxy_generations = ["1", "2"]
  }

  assert {
    condition     = ovh_cloud_project_user.tenant["proxy_1"].description != ovh_cloud_project_user.tenant["proxy_2"].description
    error_message = "Each generation is its own user."
  }
}

run "refuses_every_address" {
  command = plan

  variables {
    allowed_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.allowed_cidrs]
}

run "refuses_no_address" {
  command = plan

  variables {
    allowed_cidrs = []
  }

  expect_failures = [var.allowed_cidrs]
}
