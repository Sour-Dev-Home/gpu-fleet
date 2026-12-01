variable "name" {
  description = "Globally unique bucket name."
  type        = string
}

variable "versioning" {
  description = "Keep old versions of overwritten or deleted objects. One-way: once true, AWS only accepts \"Suspended\", never back to \"Disabled\"."
  type        = bool
  default     = false
}

variable "data_allowed_principal_arns" {
  description = "Role ARNs (wildcards allowed) that alone may Get/Put/Delete objects under inputs/ and results/; everyone else is denied. Required (no default) so a forgotten argument is a plan error, not an unlocked bucket; pass [] explicitly for no lock. Role ARNs, not assumed-role session ARNs."
  type        = list(string)
}

variable "expire_prefix_days" {
  description = "Optional: delete objects under a key prefix after this many days, as {\"inputs/footage/\" = 14}. Each key is a folder prefix ending in \"/\", each value a whole number of days >= 1. Empty (the default) adds no rule."
  type        = map(number)
  default     = {}

  validation {
    condition     = alltrue([for k, v in var.expire_prefix_days : endswith(k, "/") && v >= 1 && floor(v) == v])
    error_message = "Each prefix must end in \"/\" and each number of days must be a whole number of at least 1."
  }
}

variable "noncurrent_days" {
  description = "Days to keep an old version (only with versioning)."
  type        = number
  default     = 90
}
