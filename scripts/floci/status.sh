#!/usr/bin/env bash
# Muestra el estado de Floci y los recursos creados.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

require_aws_cli
cd "${ROOT_DIR}"

echo "=== Contenedor ==="
docker compose ps aws_floci || true

echo
echo "=== Health ==="
curl -fsS "${AWS_ENDPOINT_URL}/_floci/health" \
  | grep -o '"status":"[^"]*"' \
  || echo "No responde en ${AWS_ENDPOINT_URL}"

echo
echo "=== S3 ==="
aws_cli s3 ls || true

echo
echo "=== SQS ==="
aws_cli sqs list-queues --query 'QueueUrls' --output table || true

echo
echo "=== DynamoDB ==="
aws_cli dynamodb list-tables --query 'TableNames' --output table || true

echo
echo "=== OpenSearch ==="
aws_cli opensearch list-domain-names --query 'DomainNames' --output table || true

echo
echo "=== ElastiCache ==="
aws_cli elasticache describe-replication-groups --query 'ReplicationGroups[].ReplicationGroupId' --output table || true
