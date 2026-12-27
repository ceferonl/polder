# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project, TF_VAR_service_name in ~/.config/platform/ovhcloud-dev.secrets."
  type        = string
}

variable "storage_region" {
  description = "Object Storage region in upper case, such as RBX."
  type        = string
  default     = "RBX"
}

variable "allowed_cidrs" {
  description = "Address ranges that may read, write and list the data bucket as reader_a or as the owner."
  type        = list(string)

  validation {
    condition     = length(var.allowed_cidrs) > 0
    error_message = "allowed_cidrs must hold one range or more."
  }

  validation {
    condition     = alltrue([for cidr in var.allowed_cidrs : can(cidrhost(cidr, 0)) && !endswith(cidr, "/0")])
    error_message = "allowed_cidrs must hold valid ranges, and none that allows every address."
  }
}

variable "proxy_generations" {
  description = "Generations of the proxy user. Each generation is its own user, because a revoked credential keeps working."
  type        = list(string)
  default     = ["1"]

  validation {
    condition     = length(var.proxy_generations) > 0 && alltrue([for name in var.proxy_generations : can(regex("^[0-9]+$", name))])
    error_message = "proxy_generations must hold one number or more."
  }
}
