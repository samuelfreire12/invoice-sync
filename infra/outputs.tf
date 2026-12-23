output "demo_url" {
  value = aws_lambda_function_url.api.function_url
}

output "webhook_url" {
  value = "${aws_lambda_function_url.api.function_url}webhooks/invoices"
}

output "queue_arn" {
  value = aws_sqs_queue.invoices.arn
}

output "error_queue_arn" {
  value = aws_sqs_queue.errors.arn
}

output "account_id" {
  value = var.aws_account_id
}

output "profile" {
  value = var.aws_profile
}

output "region" {
  value = var.region
}
