# SPDX-License-Identifier: MPL-2.0
terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # The path lies outside the checkout,
  # in ~/.config/platform/ovhcloud-eu-cloud-spike-access.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET of an account admin,
# because the apply account of dev has no rights on the account.
provider "ovh" {}
