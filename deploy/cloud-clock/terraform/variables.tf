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

variable "look_image" {
  description = "Container image of the job that looks at the site, with tag or digest."
  type        = string
}

variable "engine_image" {
  description = "Container image of the engine's job, with tag or digest."
  type        = string
}

variable "parts_image" {
  description = "Container image of the jobs of the night's music, director, page and link, with tag or digest."
  type        = string
}

variable "wif_pool_name" {
  description = "The existing workload identity pool of the GitHub runs."
  type        = string
  default     = "github-pool"
}

variable "wif_provider_name" {
  description = "The existing GitHub provider in that pool; terraform imports it and adds one attribute."
  type        = string
  default     = "github-provider"
}

# Main checks the provider's attribute mapping before plan. The value must be
# an attribute the provider maps, written as attribute.<name>/<value>.
