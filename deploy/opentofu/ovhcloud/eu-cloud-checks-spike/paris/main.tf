# SPDX-License-Identifier: MPL-2.0
# Temporary cluster, database and secret in Paris for the EU cloud spike (#619).
# The private network needs the link between the project and its vRack. Dev owns that link, and this root only uses it.
locals {
  name        = "platform-eu-cloud-spike"
  region      = "EU-WEST-PAR"
  vlan_id     = 619
  subnet_cidr = "10.61.0.0/20"
}

resource "ovh_cloud_network_private_vrack" "this" {
  service_name = var.service_name
  region       = local.region
  name         = local.name
  vlan_id      = local.vlan_id
}

resource "ovh_cloud_network_private_vrack_subnet" "this" {
  service_name = var.service_name
  region       = local.region
  network_id   = ovh_cloud_network_private_vrack.this.id
  name         = local.name
  cidr         = local.subnet_cidr
  dhcp_enabled = true
  gateway_ip   = cidrhost(local.subnet_cidr, 1)
}

# NAT and one fixed outbound IP, because no node has a public IP.
resource "ovh_cloud_gateway" "this" {
  service_name = var.service_name
  region       = local.region
  name         = local.name
  subnet_ids   = [ovh_cloud_network_private_vrack_subnet.this.id]

  external_gateway = {
    enabled = true
    model   = "S"
  }
}

resource "ovh_cloud_project_kube" "this" {
  service_name = var.service_name
  region       = local.region
  name         = local.name
  plan         = "standard"

  private_network_id        = ovh_cloud_network_private_vrack.this.id
  nodes_subnet_id           = ovh_cloud_network_private_vrack_subnet.this.id
  disable_public_networking = true

  private_network_configuration {
    use_user_gateway = true
  }

  # The nodes reach the control plane through the gateway.
  depends_on = [ovh_cloud_gateway.this]
}

resource "ovh_cloud_project_kube_iprestrictions" "this" {
  service_name = var.service_name
  kube_id      = ovh_cloud_project_kube.this.id
  ips          = [var.client_cidr, "${ovh_cloud_gateway.this.current_state.external_ip}/32"]
}

resource "ovh_cloud_project_kube_nodepool" "this" {
  service_name       = var.service_name
  kube_id            = ovh_cloud_project_kube.this.id
  name               = "${local.name}-pool"
  flavor_name        = "b3-8"
  desired_nodes      = 1
  min_nodes          = 1
  max_nodes          = 1
  autoscale          = false
  availability_zones = ["eu-west-par-a"]

  # OVHcloud refuses a change of the IP restrictions while a node pool installs.
  depends_on = [ovh_cloud_project_kube_iprestrictions.this]
}

module "postgres" {
  source = "../../lakehouse/modules/postgres"

  service_name        = var.service_name
  region              = local.region
  name                = local.name
  network_id          = ovh_cloud_network_private_vrack.this.id
  subnet_id           = ovh_cloud_network_private_vrack_subnet.this.id
  plan                = "production"
  flavor              = "b3-8"
  allowed_cidrs       = [local.subnet_cidr]
  deletion_protection = false

  # The database shares the subnet with the gateway, so it comes after the gateway and goes before it, as in dev.
  depends_on = [ovh_cloud_gateway.this]
}

# Each version expires after ten minutes. No step of the spike reads this secret yet, and without okms_id it does not exist.
resource "ovh_okms_secret" "expiry" {
  count = var.okms_id == null ? 0 : 1

  okms_id = var.okms_id
  path    = "${local.name}/expiry"

  # The provider keeps the answer of the API, which can write a duration in full. "10m" would then be an inconsistent result.
  metadata = {
    deactivate_version_after = "10m0s"
  }

  version = {
    data = jsonencode({ generation = tostring(var.secret_generation) })
  }
}
