# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project, TF_VAR_service_name in ~/.config/platform/ovhcloud-dev.secrets."
  type        = string
}

variable "client_cidr" {
  description = "Own public IPv4 address of the host as a /32, allowed on the Kubernetes API."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.client_cidr)) && endswith(var.client_cidr, "/32")
    error_message = "client_cidr must be one IPv4 address that ends in /32."
  }
}

variable "okms_id" {
  description = "ID of the OKMS domain of root access. Null leaves the secret out."
  type        = string
  default     = null
}

variable "secret_generation" {
  description = "Value inside the secret. A higher number makes a new version, which starts its own ten minutes."
  type        = number
  default     = 0
}
