variable "region" {
  description = "AWS region. Mumbai is closest to the farmers and to Sarvam."
  type        = string
  default     = "ap-south-1"
}

variable "instance_type" {
  description = "The whole stack uses about 3 GB of memory, mostly the bge-m3 search model, so 8 GB leaves room for the Docker builds on first boot."
  type        = string
  default     = "t3.large"
}

variable "disk_gb" {
  description = "Docker images (about 4 GB), the search model (about 2 GB) and Postgres."
  type        = number
  default     = 40
}

variable "repo_url" {
  description = "Where the VM clones the app from."
  type        = string
  default     = "https://github.com/LuckyRathee/kisanvaani-Lucky.git"
}

variable "git_ref" {
  description = "Branch, tag or commit to run."
  type        = string
  default     = "main"
}

variable "domain" {
  description = "A domain pointed at the VM's address, for HTTPS. The mic only works over HTTPS. Leave empty to serve plain HTTP on port 80."
  type        = string
  default     = ""
}

variable "sarvam_key_parameter" {
  description = "Name of the SecureString parameter holding the Sarvam API key. Create it yourself first, so the key never goes into Terraform state."
  type        = string
  default     = "/kisanvaani/sarvam_api_key"
}

variable "snapshot_days" {
  description = "Days of daily disk snapshots to keep (tickets and photos live on this disk)."
  type        = number
  default     = 7
}
