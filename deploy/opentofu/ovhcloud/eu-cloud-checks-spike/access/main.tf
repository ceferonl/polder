# SPDX-License-Identifier: MPL-2.0
# Temporary OKMS domain of the EU cloud spike (#619), with a key, an ESO reader and rights for the apply account of dev.
locals {
  name = "platform-eu-cloud-spike"
}

data "ovh_me" "this" {}

data "ovh_me_api_oauth2_client" "apply" {
  client_id = var.apply_client_id
}

resource "ovh_okms" "this" {
  ovh_subsidiary = data.ovh_me.this.ovh_subsidiary
  region         = "eu-west-rbx"
  display_name   = local.name
}

resource "ovh_okms_service_key" "this" {
  okms_id    = ovh_okms.this.id
  name       = local.name
  type       = "oct"
  size       = 256
  operations = ["encrypt", "decrypt"]
}

resource "random_password" "eso" {
  length = 32
}

# Without a group the user lands in DEFAULT, which grants write access to the account.
resource "ovh_me_identity_group" "eso" {
  name        = "${local.name}-eso"
  description = "ESO reader of ${local.name}, no role"
  role        = "NONE"
}

resource "ovh_me_identity_user" "eso" {
  login    = "${local.name}-eso"
  group    = ovh_me_identity_group.eso.name
  email    = data.ovh_me.this.email
  password = random_password.eso.result
}

resource "ovh_me_identity_user_token" "eso" {
  user_login  = ovh_me_identity_user.eso.login
  name        = "${local.name}-eso"
  description = "ESO reader for ${local.name}"
}

resource "ovh_iam_policy" "eso_read" {
  name        = "${local.name}-eso-read"
  description = "Read the secrets of the OKMS domain of ${local.name}"
  identities  = [ovh_me_identity_user.eso.urn]
  resources   = [ovh_okms.this.iam.urn]
  allow = [
    "okms:apikms:secret/get",
    "okms:apikms:secret/version/getData",
  ]
}

resource "ovh_iam_policy" "apply_secrets" {
  name        = "${local.name}-apply-secrets"
  description = "Write and delete the secrets of the OKMS domain of ${local.name}"
  identities  = [data.ovh_me_api_oauth2_client.apply.identity]
  resources   = [ovh_okms.this.iam.urn]
  allow = [
    "okms:apikms:secret/get",
    "okms:apikms:secret/create",
    "okms:apikms:secret/version/getData",
    "okms:apikms:secret/version/create",
    "okms:apikms:secret/updateMetadata",
    "okms:apiovh:secret/get",
    "okms:apiovh:secret/create",
    "okms:apiovh:secret/edit",
    "okms:apiovh:secret/version/getData",
    "okms:apiovh:secret/version/create",
    "okms:apiovh:secret/updateMetadata",
    "okms:apiovh:secret/delete",
  ]
}
