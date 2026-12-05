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

variable "require_conditional_standard_writes" {
  description = "Deny, for every principal, a PutObject under inputs/ and results/ that lacks If-None-Match or sets a storage class other than STANDARD (ADR 0069). Off by default; only the unversioned results bucket turns it on."
  type        = bool
  default     = false
}

variable "expire_prefix_days" {
  description = "Optional: delete objects under a key prefix after this many days, as {\"inputs/footage/\" = 14}. Each key is a lowercase folder prefix such as \"inputs/footage/\" (letters, digits, \"-\", ending in \"/\"), each value a whole number of days >= 1. Empty (the default) adds no rule."
  type        = map(number)
  default     = {}

  validation {
    condition     = alltrue([for k, v in var.expire_prefix_days : can(regex("^[a-z0-9-]+(/[a-z0-9-]+)*/$", k)) && v >= 1 && floor(v) == v])
    error_message = "Each prefix must be lowercase letters, digits and \"-\" in folders ending in \"/\" (such as \"inputs/footage/\"), with no leading \"/\", empty folder or \"..\"; each number of days must be a whole number of at least 1."
  }
}

variable "noncurrent_days" {
  description = "Days to keep an old version (only with versioning)."
  type        = number
  default     = 90
}
