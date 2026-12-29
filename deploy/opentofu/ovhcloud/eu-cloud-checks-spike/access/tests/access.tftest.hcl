mock_provider "ovh" {
  mock_resource "ovh_okms" {
    defaults = {
      id            = "okms-spike"
      rest_endpoint = "https://eu-west-rbx.okms.ovh.net"
      iam = {
        urn          = "urn:v1:eu:resource:okms:okms-spike"
        id           = "okms-spike"
        display_name = "platform-eu-cloud-spike"
        tags         = {}
      }
    }
  }

  mock_resource "ovh_me_identity_user" {
    defaults = {
      urn = "urn:v1:eu:identity:user:account/platform-eu-cloud-spike-eso"
    }
  }

  mock_data "ovh_me" {
    defaults = {
      email          = "admin@example.invalid"
      ovh_subsidiary = "NL"
    }
  }

  mock_data "ovh_me_api_oauth2_client" {
    defaults = {
      identity = "urn:v1:eu:identity:credential:account/oauth2-apply"
    }
  }
}

variables {
  apply_client_id = "apply"
}

run "only_the_spike_domain" {
  assert {
    condition = alltrue([
      for policy in [ovh_iam_policy.eso_read, ovh_iam_policy.apply_secrets] :
      toset(policy.resources) == toset(["urn:v1:eu:resource:okms:okms-spike"])
    ])
    error_message = "Both policies reach only the domain of the spike."
  }

  assert {
    condition     = toset(ovh_iam_policy.apply_secrets.identities) == toset(["urn:v1:eu:identity:credential:account/oauth2-apply"])
    error_message = "The write policy belongs to the apply account of dev."
  }

  assert {
    condition     = toset(ovh_iam_policy.eso_read.allow) == toset(["okms:apikms:secret/get", "okms:apikms:secret/version/getData"])
    error_message = "The ESO user only reads."
  }

  assert {
    condition     = ovh_me_identity_group.eso.role == "NONE"
    error_message = "The group of the ESO user has no role."
  }
}
