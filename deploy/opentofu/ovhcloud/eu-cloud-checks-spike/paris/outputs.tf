# SPDX-License-Identifier: MPL-2.0
output "kubeconfig" {
  description = "Admin kubeconfig of the cluster."
  value       = ovh_cloud_project_kube.this.kubeconfig
  sensitive   = true
}

output "kube_id" {
  description = "ID of the MKS cluster."
  value       = ovh_cloud_project_kube.this.id
}

output "gateway_ip" {
  description = "External IPv4 address of the gateway, the single outbound IP of the pods."
  value       = ovh_cloud_gateway.this.current_state.external_ip
}

output "database_id" {
  description = "ID of the database service."
  value       = module.postgres.cluster_id
}

output "secret_path" {
  description = "Path of the secret with expiring versions, or null without an OKMS domain."
  value       = one(ovh_okms_secret.expiry[*].path)
}
