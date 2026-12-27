# SPDX-License-Identifier: MPL-2.0
output "s3_endpoint" {
  description = "S3 endpoint URL of the buckets."
  value       = "https://s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  description = "S3 region of the buckets."
  value       = lower(var.storage_region)
}

output "buckets" {
  description = "Bucket name per purpose: data, proxy, logs_plain and logs_locked."
  value       = { for name, bucket in ovh_cloud_storage_object_bucket.this : replace(name, "-", "_") => bucket.name }
}

output "user_keys" {
  description = "S3 keys per user: owner, reader_a, reader_b and proxy_<generation>."
  value = {
    for name, credential in merge(
      { owner = ovh_cloud_project_user_s3_credential.owner },
      ovh_cloud_project_user_s3_credential.tenant,
      ) : name => {
      access_key_id     = credential.access_key_id
      secret_access_key = credential.secret_access_key
    }
  }
  sensitive = true
}
