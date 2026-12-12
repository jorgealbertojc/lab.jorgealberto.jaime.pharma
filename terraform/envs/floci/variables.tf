variable "environment" {
  description = "Entorno de Terraform. Solo 'floci' usa el emulador local."
  type        = string
  default     = "floci"

  validation {
    condition     = contains(["floci", "staging"], var.environment)
    error_message = "environment debe ser 'floci' o 'staging'."
  }
}

variable "aws_endpoint" {
  description = "Endpoint del emulador Floci."
  type        = string
  default     = "http://localhost:4566"
}

variable "aws_region" {
  description = "Región AWS usada por Floci."
  type        = string
  default     = "us-east-1"
}

variable "documents_bucket" {
  description = "Bucket S3 de documentos."
  type        = string
  default     = "pharma-docs"
}

variable "documents_prefix" {
  description = "Prefijo opcional para las notificaciones S3. Vacío = todo el bucket."
  type        = string
  default     = ""
}

variable "sqs_documents_queue" {
  description = "Cola SQS de eventos de documentos."
  type        = string
  default     = "pharma-docs-events"
}

variable "sqs_documents_dlq" {
  description = "Dead-letter queue de eventos de documentos."
  type        = string
  default     = "pharma-docs-events-dlq"
}

variable "sqs_max_receive_count" {
  description = "Intentos antes de enviar un mensaje a la DLQ."
  type        = number
  default     = 5
}

variable "inventory_table" {
  description = "Tabla DynamoDB de inventario."
  type        = string
  default     = "pharma-inventory"
}

variable "opensearch_domain" {
  description = "Dominio OpenSearch del corpus documental."
  type        = string
  default     = "pharma-docs"
}

variable "cache_replication_group" {
  description = "Replication group de ElastiCache para caché y memoria."
  type        = string
  default     = "pharma-cache"
}

variable "cache_engine" {
  description = "Motor de ElastiCache (valkey en local y staging)."
  type        = string
  default     = "valkey"
}

variable "cache_node_type" {
  description = "Tipo de nodo de ElastiCache."
  type        = string
  default     = "cache.t3.micro"
}

variable "cache_port" {
  description = "Puerto del replication group. En Floci el proxy público usa 6479."
  type        = number
  default     = 6479
}
