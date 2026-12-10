#!/usr/bin/env bash
# Crea (de forma idempotente) los recursos base de Floci.
#
# Recursos:
#   - S3: bucket de documentos con versionado y cifrado SSE-S3.
#   - DynamoDB: tabla de inventario con GSIs por nombre y categoría.
#   - OpenSearch: dominio con un nodo.
#   - ElastiCache: replication group Valkey.
#   - SSM Parameter Store y Secrets Manager: configuración local.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

require_aws_cli

BUCKET="${S3_DOCUMENTS_BUCKET:-pharma-docs}"
TABLE="${DYNAMODB_INVENTORY_TABLE:-pharma-inventory}"
DOMAIN="${OPENSEARCH_DOMAIN:-pharma-docs}"
INDEX="${OPENSEARCH_INDEX:-pharma_docs_nomic_768}"
CACHE_GROUP="${ELASTICACHE_REPLICATION_GROUP:-pharma-cache}"
SECRET_NAME="pharma/floci/app"

echo "Bootstrap de Floci en ${AWS_ENDPOINT_URL}"

# ------------------------------------------------------------
# S3
# ------------------------------------------------------------
if aws_cli s3api head-bucket --bucket "${BUCKET}" >/dev/null 2>&1; then
  echo "S3: bucket '${BUCKET}' ya existe."
else
  aws_cli s3api create-bucket --bucket "${BUCKET}" >/dev/null
  echo "S3: bucket '${BUCKET}' creado."
fi

aws_cli s3api put-bucket-versioning \
  --bucket "${BUCKET}" \
  --versioning-configuration Status=Enabled >/dev/null
aws_cli s3api put-bucket-encryption \
  --bucket "${BUCKET}" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}' >/dev/null
echo "S3: versionado y cifrado AES256 configurados."

# ------------------------------------------------------------
# DynamoDB
# ------------------------------------------------------------
if aws_cli dynamodb describe-table --table-name "${TABLE}" >/dev/null 2>&1; then
  echo "DynamoDB: tabla '${TABLE}' ya existe."
else
  aws_cli dynamodb create-table \
    --table-name "${TABLE}" \
    --attribute-definitions \
      AttributeName=product_id,AttributeType=S \
      AttributeName=name,AttributeType=S \
      AttributeName=category,AttributeType=S \
    --key-schema AttributeName=product_id,KeyType=HASH \
    --global-secondary-indexes \
      '[{"IndexName":"name-index","KeySchema":[{"AttributeName":"name","KeyType":"HASH"}],"Projection":{"ProjectionType":"ALL"}},{"IndexName":"category-index","KeySchema":[{"AttributeName":"category","KeyType":"HASH"}],"Projection":{"ProjectionType":"ALL"}}]' \
    --billing-mode PAY_PER_REQUEST >/dev/null
  aws_cli dynamodb wait table-exists --table-name "${TABLE}" || true
  echo "DynamoDB: tabla '${TABLE}' creada con GSIs name-index y category-index."
fi

# ------------------------------------------------------------
# OpenSearch
# ------------------------------------------------------------
if aws_cli opensearch describe-domain --domain-name "${DOMAIN}" >/dev/null 2>&1; then
  echo "OpenSearch: dominio '${DOMAIN}' ya existe."
else
  echo "OpenSearch: creando dominio '${DOMAIN}' (puede tardar)..."
  aws_cli opensearch create-domain \
    --domain-name "${DOMAIN}" \
    --engine-version OpenSearch_2.11 \
    --cluster-config InstanceType=t3.small.search,InstanceCount=1 \
    --ebs-options EBSEnabled=true,VolumeType=gp3,VolumeSize=10 >/dev/null
fi

for _ in $(seq 1 60); do
  PROCESSING="$(aws_cli opensearch describe-domain \
    --domain-name "${DOMAIN}" \
    --query 'DomainStatus.Processing' \
    --output text 2>/dev/null || echo True)"
  [[ "${PROCESSING}" == "False" ]] && break
  sleep 2
done

# ------------------------------------------------------------
# ElastiCache
# ------------------------------------------------------------
if aws_cli elasticache describe-replication-groups \
  --replication-group-id "${CACHE_GROUP}" >/dev/null 2>&1; then
  echo "ElastiCache: replication group '${CACHE_GROUP}' ya existe."
else
  echo "ElastiCache: creando '${CACHE_GROUP}'..."
  aws_cli elasticache create-replication-group \
    --replication-group-id "${CACHE_GROUP}" \
    --replication-group-description "Cache local del agente farmaceutico" \
    --engine valkey \
    --cache-node-type cache.t3.micro \
    --num-node-groups 1 \
    --replicas-per-node-group 0 >/dev/null
fi

# ------------------------------------------------------------
# SSM Parameter Store
# ------------------------------------------------------------
put_param() {
  local name="$1"
  local value="$2"
  aws_cli ssm put-parameter \
    --name "${name}" \
    --value "${value}" \
    --type String \
    --overwrite >/dev/null
}

put_param "/pharma/floci/aws-endpoint" "${AWS_ENDPOINT_URL}"
put_param "/pharma/floci/documents-bucket" "${BUCKET}"
put_param "/pharma/floci/inventory-table" "${TABLE}"
put_param "/pharma/floci/opensearch-domain" "${DOMAIN}"
put_param "/pharma/floci/opensearch-index" "${INDEX}"
put_param "/pharma/floci/elasticache-group" "${CACHE_GROUP}"
echo "SSM: parámetros /pharma/floci/* configurados."

# ------------------------------------------------------------
# Secrets Manager (placeholder local, sin secretos reales)
# ------------------------------------------------------------
if aws_cli secretsmanager describe-secret \
  --secret-id "${SECRET_NAME}" >/dev/null 2>&1; then
  aws_cli secretsmanager put-secret-value \
    --secret-id "${SECRET_NAME}" \
    --secret-string '{"note":"placeholder local de Floci"}' >/dev/null
  echo "Secrets Manager: secreto '${SECRET_NAME}' actualizado."
else
  aws_cli secretsmanager create-secret \
    --name "${SECRET_NAME}" \
    --secret-string '{"note":"placeholder local de Floci"}' >/dev/null
  echo "Secrets Manager: secreto '${SECRET_NAME}' creado."
fi

# ------------------------------------------------------------
# Resumen
# ------------------------------------------------------------
OS_ENDPOINT="$(aws_cli opensearch describe-domain \
  --domain-name "${DOMAIN}" \
  --query 'DomainStatus.Endpoint' \
  --output text 2>/dev/null || echo 'no disponible')"
CACHE_ENDPOINT="$(aws_cli elasticache describe-replication-groups \
  --replication-group-id "${CACHE_GROUP}" \
  --query 'ReplicationGroups[0].NodeGroups[0].PrimaryEndpoint.Address' \
  --output text 2>/dev/null || echo 'no disponible')"
CACHE_PORT="$(aws_cli elasticache describe-replication-groups \
  --replication-group-id "${CACHE_GROUP}" \
  --query 'ReplicationGroups[0].NodeGroups[0].PrimaryEndpoint.Port' \
  --output text 2>/dev/null || echo 'no disponible')"

echo
echo "Bootstrap completado."
echo "  S3:          s3://${BUCKET}"
echo "  DynamoDB:    ${TABLE}"
echo "  OpenSearch:  ${OS_ENDPOINT}"
echo "  ElastiCache: ${CACHE_ENDPOINT}:${CACHE_PORT}"
