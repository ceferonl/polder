# SPDX-License-Identifier: MPL-2.0
terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # The path lies outside the checkout,
  # in ~/.config/platform/ovhcloud-eu-cloud-spike-paris.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET of the apply account of dev.
provider "ovh" {}
