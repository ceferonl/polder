# SPDX-License-Identifier: MPL-2.0
output "okms_id" {
  description = "ID of the OKMS domain."
  value       = ovh_okms.this.id
}

output "okms_rest_endpoint" {
  description = "REST endpoint of the OKMS domain, server of the SecretStore."
  value       = ovh_okms.this.rest_endpoint
}

output "okms_key_id" {
  description = "ID of the service key for the encryption check."
  value       = ovh_okms_service_key.this.id
  sensitive   = true
}

output "eso_okms_token" {
  description = "Personal access token of the ESO reader user."
  value       = ovh_me_identity_user_token.eso.token
  sensitive   = true
}
