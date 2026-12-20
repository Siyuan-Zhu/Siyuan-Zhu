variable "project" {
  type    = string
  default = "git-readme-features"
}

variable "region" {
  type    = string
  default = "us-east1"
}

variable "github_repo" {
  type    = string
  default = "Siyuan-Zhu/Siyuan-Zhu"
}

variable "clock_image" {
  description = "Container image of the clock job, with tag or digest."
  type        = string
}

variable "wif_pool_name" {
  description = "Short id of the existing workload identity pool."
  type        = string
}

variable "wif_provider_name" {
  description = "Short id of the existing provider in that pool. Main checks its attribute mapping and condition before plan."
  type        = string
}

# Main checks the provider's attribute mapping before plan. The value must be
# an attribute the provider maps, written as attribute.<name>/<value>.
variable "wif_principal_attribute" {
  type    = string
  default = "attribute.environment/site-publish"
}
