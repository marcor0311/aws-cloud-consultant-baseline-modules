terraform {
  required_version = ">= 1.9.0, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.71.0"
    }
  }
}

variable "endpoint" {
  type = string
  validation {
    condition     = can(regex("^https://127[.]0[.]0[.]1:[0-9]+$", var.endpoint))
    error_message = "El emulador debe estar en loopback con HTTPS."
  }
}

variable "prefix" {
  type = string
}

variable "account" {
  type = string
}

variable "customer_managed_queue_and_logs" {
  type    = bool
  default = false
}

provider "aws" {
  region                      = "us-east-1"
  s3_use_path_style           = true
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_region_validation      = true
  skip_requesting_account_id  = true

  endpoints {
    cloudwatchlogs = var.endpoint
    dynamodb       = var.endpoint
    iam            = var.endpoint
    kms            = var.endpoint
    lambda         = var.endpoint
    s3             = var.endpoint
    sqs            = var.endpoint
    sts            = var.endpoint
  }
}

locals {
  bucket_name    = "${var.prefix}-objects"
  log_group_name = "/aws/lambda/${var.prefix}"
  tags = {
    Project     = "baseline-poc"
    Environment = "test"
    Owner       = "baseline-integration"
    CostCenter  = "test"
  }
  key_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DelegateAccount"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${var.account}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "S3Notifications"
        Effect    = "Allow"
        Principal = { Service = "s3.amazonaws.com" }
        Action    = ["kms:Decrypt", "kms:GenerateDataKey"]
        Resource  = "*"
      },
      {
        Sid       = "CloudWatchLogs"
        Effect    = "Allow"
        Principal = { Service = "logs.us-east-1.amazonaws.com" }
        Action    = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey"]
        Resource  = "*"
        Condition = { ArnEquals = { "kms:EncryptionContext:aws:logs:arn" = "arn:aws:logs:us-east-1:${var.account}:log-group:${local.log_group_name}" } }
      },
    ]
  })
}

module "kms" {
  source      = "../../aws/kms"
  alias_name  = "alias/${var.prefix}"
  tags        = local.tags
  policy_json = var.customer_managed_queue_and_logs ? local.key_policy : null
}

module "bucket" {
  source      = "../../aws/s3"
  bucket_name = local.bucket_name
  kms_key_arn = module.kms.key_arn
  tags        = local.tags
}

module "table" {
  source                      = "../../aws/dynamodb"
  table_name                  = "${var.prefix}-items"
  sort_key                    = null
  kms_key_arn                 = module.kms.key_arn
  deletion_protection_enabled = false
  tags                        = local.tags
}

module "queue" {
  source                     = "../../aws/sqs"
  name                       = var.prefix
  visibility_timeout_seconds = 30
  max_receive_count          = 2
  kms_key_arn                = var.customer_managed_queue_and_logs ? module.kms.key_arn : null
  s3_source                  = { bucket_arn = module.bucket.bucket_arn, account_id = var.account }
  tags                       = local.tags
}

module "logs" {
  source            = "../../aws/cloudwatch-logs"
  name              = local.log_group_name
  retention_in_days = 30
  kms_key_arn       = var.customer_managed_queue_and_logs ? module.kms.key_arn : null
  tags              = local.tags
}

module "role" {
  source              = "../../aws/iam"
  role_name           = "${var.prefix}-execution"
  queue_arns          = [module.queue.queue_arn]
  log_group_arns      = [module.logs.log_group_arn]
  dynamodb_table_arns = [module.table.table_arn]
  kms_key_arns        = var.customer_managed_queue_and_logs ? [module.kms.key_arn] : []
  tags                = local.tags
}

module "function" {
  source         = "../../aws/lambda"
  function_name  = var.prefix
  role_arn       = module.role.role_arn
  log_group_name = module.logs.log_group_name
  filename       = "${path.module}/fixture.zip"
  handler        = "fixture.handler"
  runtime        = "python3.12"
  timeout        = 5
  environment_variables = {
    TABLE_NAME        = module.table.table_name
    DYNAMODB_ENDPOINT = var.endpoint
  }
  sqs_event_source = {
    queue_arn                  = module.queue.queue_arn
    visibility_timeout_seconds = 30
  }
  tags = local.tags
}

resource "aws_s3_bucket_notification" "fixture" {
  bucket = module.bucket.bucket_id
  queue {
    queue_arn = module.queue.queue_arn
    events    = ["s3:ObjectCreated:*"]
  }
}

output "fixture" {
  value = {
    bucket    = module.bucket.bucket_id
    dlq_url   = module.queue.dead_letter_queue_url
    function  = module.function.function_name
    log_group = module.logs.log_group_name
    role      = module.role.role_name
    table     = module.table.table_name
  }
}
