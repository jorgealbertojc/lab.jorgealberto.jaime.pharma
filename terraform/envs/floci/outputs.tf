output "documents_bucket" {
  description = "Bucket S3 de documentos."
  value       = aws_s3_bucket.documents.bucket
}

output "documents_bucket_arn" {
  description = "ARN del bucket S3 de documentos."
  value       = aws_s3_bucket.documents.arn
}

output "documents_queue_url" {
  description = "URL de la cola SQS de eventos."
  value       = aws_sqs_queue.documents.id
}

output "documents_queue_arn" {
  description = "ARN de la cola SQS de eventos."
  value       = aws_sqs_queue.documents.arn
}

output "documents_dlq_url" {
  description = "URL de la dead-letter queue."
  value       = aws_sqs_queue.documents_dlq.id
}

output "inventory_table" {
  description = "Nombre de la tabla DynamoDB de inventario."
  value       = aws_dynamodb_table.inventory.name
}

output "inventory_table_arn" {
  description = "ARN de la tabla DynamoDB de inventario."
  value       = aws_dynamodb_table.inventory.arn
}
