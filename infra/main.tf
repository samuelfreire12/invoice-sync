locals {
  name           = "invoice-sync"
  max_deliveries = 6
  worker_timeout = 45

  functions = {
    api = {
      handler = "invoice_sync.api.handler"
      timeout = 15
    }
    worker = {
      handler = "invoice_sync.worker.handler"
      timeout = local.worker_timeout
    }
  }
}

# --- Storage -----------------------------------------------------------------

resource "aws_dynamodb_table" "events" {
  name     = local.name
  hash_key = "event_id"

  # Fixed capacity, because the always-free tier covers it. On-demand is not included.
  billing_mode   = "PROVISIONED"
  read_capacity  = 5
  write_capacity = 5

  attribute {
    name = "event_id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}

# --- Queues ------------------------------------------------------------------

resource "aws_sqs_queue" "errors" {
  name                      = "${local.name}-errors"
  message_retention_seconds = 1209600 # 14 days, the maximum
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "invoices" {
  name                    = local.name
  sqs_managed_sse_enabled = true

  # AWS recommends at least six times the function timeout.
  visibility_timeout_seconds = local.worker_timeout * 6

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.errors.arn
    maxReceiveCount     = local.max_deliveries
  })
}

# --- Permissions: each function gets only what it uses -------------------------

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "function" {
  for_each = local.functions

  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.function[each.key].arn}:*"]
  }

  statement {
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.events.arn]
  }

  statement {
    actions = ["ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.region}:${var.aws_account_id}:parameter/${local.name}/${each.key == "api" ? "webhook-secret" : "hubspot-token"}",
    ]
  }

  statement {
    actions   = ["sqs:SendMessage"]
    resources = [each.key == "api" ? aws_sqs_queue.invoices.arn : aws_sqs_queue.errors.arn]
  }

  dynamic "statement" {
    for_each = each.key == "worker" ? [1] : []
    content {
      actions = [
        "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility",
      ]
      resources = [aws_sqs_queue.invoices.arn]
    }
  }
}

resource "aws_iam_role" "function" {
  for_each           = local.functions
  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role_policy" "function" {
  for_each = local.functions
  name     = "access"
  role     = aws_iam_role.function[each.key].id
  policy   = data.aws_iam_policy_document.function[each.key].json
}

# --- Functions ---------------------------------------------------------------

data "archive_file" "code" {
  type        = "zip"
  source_dir  = "${path.module}/../src"
  output_path = "${path.module}/build/code.zip"
  excludes    = ["**/__pycache__/**", "**/.DS_Store"]
}

resource "aws_cloudwatch_log_group" "function" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 14
}

resource "aws_lambda_function" "function" {
  for_each = local.functions

  function_name    = "${local.name}-${each.key}"
  role             = aws_iam_role.function[each.key].arn
  handler          = each.value.handler
  timeout          = each.value.timeout
  runtime          = "python3.13"
  architectures    = ["arm64"]
  memory_size      = 256
  filename         = data.archive_file.code.output_path
  source_code_hash = data.archive_file.code.output_base64sha256

  environment {
    variables = {
      TABLE           = aws_dynamodb_table.events.name
      QUEUE_URL       = aws_sqs_queue.invoices.url
      DEAD_LETTER_URL = aws_sqs_queue.errors.url
      SECRETS_PREFIX  = "/${local.name}"
      MAX_DELIVERIES  = local.max_deliveries
    }
  }

  depends_on = [aws_iam_role_policy.function, aws_cloudwatch_log_group.function]
}

# Public address. Webhooks are protected by their signature, not by AWS credentials.
# The provider (6.28 or later) also adds the two permissions a public address needs.
resource "aws_lambda_function_url" "api" {
  function_name      = aws_lambda_function.function["api"].function_name
  authorization_type = "NONE"
}

resource "aws_lambda_event_source_mapping" "worker" {
  event_source_arn        = aws_sqs_queue.invoices.arn
  function_name           = aws_lambda_function.function["worker"].arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = 2 # protects HubSpot's rate limits, and the bill
  }
}

# --- Alerts ------------------------------------------------------------------

resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  alarm_name          = "${local.name}-invoices-need-attention"
  alarm_description   = "At least one invoice is in the error queue. See 'Repair failed invoices' in the README."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.errors.name }
  statistic           = "Maximum"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  period              = 300
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_budgets_budget" "monthly" {
  name         = local.name
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = ["ACTUAL", "FORECASTED"]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = 100
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value
      subscriber_email_addresses = [var.alert_email]
    }
  }
}
