# Terraform para Floci

Configuración para los recursos de las fases 3, 4 y 5: bucket S3 de documentos,
cola SQS de eventos, DLQ, notificación `S3 -> SQS`, tabla DynamoDB de inventario
con sus GSIs y dominio OpenSearch.

ElastiCache sigue creándose con `scripts/floci/bootstrap.sh` hasta la Fase 6.
El bootstrap mantiene la creación idempotente de OpenSearch para entornos ya
existentes; en un entorno limpio, Terraform es la fuente de verdad.

## Uso

```bash
cd terraform/envs/floci
terraform init
terraform fmt -check
terraform validate
terraform plan
terraform apply
```

El estado es local (`terraform.tfstate`) y está gitignoreado.

## Recursos ya creados por bootstrap

Si `bootstrap.sh` ya creó el bucket, las colas o la tabla, Terraform fallará al
intentarlos crear. En un Floci local se puede optar por:

1. Recrear el entorno desde cero: `./scripts/floci/reset.sh` y después
   `terraform apply`.
2. Importar los recursos existentes:

```bash
terraform import aws_s3_bucket.documents pharma-docs
terraform import aws_s3_bucket_versioning.documents pharma-docs
terraform import aws_s3_bucket_server_side_encryption_configuration.documents pharma-docs
terraform import aws_s3_bucket_lifecycle_configuration.documents pharma-docs
terraform import aws_s3_bucket_notification.documents pharma-docs
terraform import aws_sqs_queue.documents_dlq \
  https://sqs.us-east-1.amazonaws.com/000000000000/pharma-docs-events-dlq
terraform import aws_sqs_queue.documents \
  https://sqs.us-east-1.amazonaws.com/000000000000/pharma-docs-events
terraform import aws_sqs_queue_policy.documents \
  https://sqs.us-east-1.amazonaws.com/000000000000/pharma-docs-events
terraform import aws_dynamodb_table.inventory pharma-inventory
terraform import aws_opensearch_domain.documents pharma-docs
```

Después de importar, revisar `terraform plan` antes de aplicar.
