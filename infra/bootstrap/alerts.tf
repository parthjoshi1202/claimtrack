variable "alert_email" {
  description = "Email address for CloudWatch alarm notifications"
  type        = string
  default     = "pjoshi4@lakeheadu.ca"
}

resource "aws_sns_topic" "alerts" {
  name = "claimtrack-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

output "alerts_topic_arn" {
  description = "ARN of the persistent SNS alert topic"
  value       = aws_sns_topic.alerts.arn
}