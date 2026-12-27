mock_provider "ovh" {
  mock_resource "ovh_cloud_gateway" {
    defaults = {
      current_state = {
        name        = "platform-eu-cloud-spike"
        description = null
        status      = "ACTIVE"
        external_ip = "198.51.100.61"
        external_gateway = {
          enabled = true
          model   = "S"
        }
        subnets = []
        location = {
          region            = "EU-WEST-PAR"
          availability_zone = null
        }
      }
    }
  }
}

variables {
  service_name = "0123456789abcdef0123456789abcdef"
  client_cidr  = "192.0.2.10/32"
}

run "one_region_and_an_own_network" {
  assert {
    condition = alltrue([
      for region in [
        ovh_cloud_network_private_vrack.this.region,
        ovh_cloud_network_private_vrack_subnet.this.region,
        ovh_cloud_gateway.this.region,
        ovh_cloud_project_kube.this.region,
      ] : region == "EU-WEST-PAR"
    ])
    error_message = "Everything stands in Paris."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack.this.vlan_id == 619
    error_message = "The network has VLAN 619."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.this.cidr == "10.61.0.0/20" && ovh_cloud_network_private_vrack_subnet.this.gateway_ip == "10.61.0.1"
    error_message = "The subnet is 10.61.0.0/20, and its first address is the gateway."
  }

  assert {
    condition = alltrue([
      for name in [
        ovh_cloud_network_private_vrack.this.name,
        ovh_cloud_network_private_vrack_subnet.this.name,
        ovh_cloud_gateway.this.name,
        ovh_cloud_project_kube.this.name,
        ovh_cloud_project_kube_nodepool.this.name,
      ] : startswith(name, "platform-eu-cloud-spike")
    ])
    error_message = "The leftover check finds every resource by its name."
  }
}

run "one_node_behind_the_gateway" {
  assert {
    condition     = ovh_cloud_project_kube.this.plan == "standard" && ovh_cloud_project_kube.this.disable_public_networking
    error_message = "The cluster has plan standard and no public network."
  }

  assert {
    condition = (
      ovh_cloud_project_kube_nodepool.this.flavor_name == "b3-8"
      && ovh_cloud_project_kube_nodepool.this.desired_nodes == 1
      && ovh_cloud_project_kube_nodepool.this.max_nodes == 1
      && tolist(ovh_cloud_project_kube_nodepool.this.availability_zones) == tolist(["eu-west-par-a"])
    )
    error_message = "The node pool is one b3-8 in one zone."
  }

  assert {
    condition     = toset(ovh_cloud_project_kube_iprestrictions.this.ips) == toset(["192.0.2.10/32", "198.51.100.61/32"])
    error_message = "Only the host and the gateway reach the API of the cluster."
  }
}

run "no_secret_without_a_domain" {
  assert {
    condition     = length(ovh_okms_secret.expiry) == 0 && output.secret_path == null
    error_message = "Without okms_id there is no secret."
  }
}

run "secret_with_an_end" {
  variables {
    okms_id           = "okms-spike"
    secret_generation = 3
  }

  assert {
    condition     = ovh_okms_secret.expiry[0].okms_id == "okms-spike" && ovh_okms_secret.expiry[0].metadata.deactivate_version_after == "10m0s"
    error_message = "A version in the domain of the spike ends after ten minutes."
  }

  assert {
    condition     = ovh_okms_secret.expiry[0].version.data == "{\"generation\":\"3\"}"
    error_message = "The generation is the value, so a new one makes a new version."
  }

  assert {
    condition     = output.secret_path == "platform-eu-cloud-spike/expiry"
    error_message = "The output names the path of the secret."
  }
}

run "refuse_a_range" {
  command = plan

  variables {
    client_cidr = "192.0.2.0/24"
  }

  expect_failures = [var.client_cidr]
}
