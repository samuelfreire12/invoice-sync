variable "aws_account_id" {
  description = "The only account where this project may be created (12 digits)."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "The account ID must have 12 digits."
  }
}

variable "alert_email" {
  description = "Receives the error queue and spending alerts."
  type        = string
}

variable "aws_profile" {
  description = "AWS CLI profile to use. It is never the default one, to protect other accounts."
  type        = string
  default     = "invoice-sync"

  validation {
    condition     = var.aws_profile != "default" && var.aws_profile != ""
    error_message = "Use a named profile, not the default one."
  }
}

variable "region" {
  description = "New AWS accounts can only use the Region that AWS assigned to them."
  type        = string
}

variable "monthly_budget_usd" {
  description = "An email is sent when spending passes this amount or is expected to. It does not stop AWS."
  type        = number
  default     = 1
}
