#!/usr/bin/env bash
# Crea (de forma idempotente) los recursos base de Floci.
#
# Recursos:
#   - S3: bucket de documentos con versionado y cifrado SSE-S3.
#   - DynamoDB: tabla de inventario (PK codigo + SK lote) con GSIs por
#     producto y categoría.
#   - OpenSearch: dominio con un nodo.
#   - ElastiCache: replication group Valkey.
#   - SSM Parameter Store y Secrets Manager: configuración local.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

require_aws_cli

BUCKET="${S3_DOCUMENTS_BUCKET:-pharma-docs}"
PREFIX="${S3_DOCUMENTS_PREFIX:-}"
TABLE="${DYNAMODB_INVENTORY_TABLE:-pharma-inventory}"
DOMAIN="${OPENSEARCH_DOMAIN:-pharma-docs}"
INDEX="${OPENSEARCH_INDEX:-pharma_docs_nomic_768}"
CACHE_GROUP="${ELASTICACHE_REPLICATION_GROUP:-pharma-cache}"
SQS_QUEUE="${SQS_DOCUMENTS_QUEUE:-pharma-docs-events}"
SQS_DLQ="${SQS_DOCUMENTS_DLQ:-pharma-docs-events-dlq}"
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
# SQS: eventos de documentos + DLQ
# ------------------------------------------------------------
DLQ_URL="$(aws_cli sqs create-queue \
  --queue-name "${SQS_DLQ}" \
  --attributes MessageRetentionPeriod=1209600 \
  --query 'QueueUrl' --output text)"
QUEUE_URL="$(aws_cli sqs create-queue \
  --queue-name "${SQS_QUEUE}" \
  --attributes VisibilityTimeout=30,MessageRetentionPeriod=86400 \
  --query 'QueueUrl' --output text)"
DLQ_ARN="$(aws_cli sqs get-queue-attributes \
  --queue-url "${DLQ_URL}" \
  --attribute-names QueueArn \
  --query 'Attributes.QueueArn' --output text)"
QUEUE_ARN="$(aws_cli sqs get-queue-attributes \
  --queue-url "${QUEUE_URL}" \
  --attribute-names QueueArn \
  --query 'Attributes.QueueArn' --output text)"

ATTRS_JSON="$(python3 - "${QUEUE_ARN}" "${DLQ_ARN}" <<'PY'
import json
import sys

queue_arn, dlq_arn = sys.argv[1:3]
print(json.dumps({"RedrivePolicy": json.dumps({
    "deadLetterTargetArn": dlq_arn,
    "maxReceiveCount": "5",
})}))
PY
)"
POLICY_JSON="$(python3 - "${QUEUE_ARN}" "${DLQ_ARN}" "${BUCKET}" <<'PY'
import json
import sys

queue_arn, _, bucket = sys.argv[1:4]
policy = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {"Service": "s3.amazonaws.com"},
            "Action": "sqs:SendMessage",
            "Resource": queue_arn,
            "Condition": {
                "ArnEquals": {"aws:SourceArn": f"arn:aws:s3:::{bucket}"}
            },
        }
    ],
}
print(json.dumps({"Policy": json.dumps(policy)}))
PY
)"
POLICY_FILE="$(mktemp)"
ATTRS_FILE="$(mktemp)"
NOTIFICATION_FILE="$(mktemp)"
trap 'rm -f "${POLICY_FILE}" "${ATTRS_FILE}" "${NOTIFICATION_FILE}"' EXIT
printf '%s' "${POLICY_JSON}" > "${POLICY_FILE}"
printf '%s' "${ATTRS_JSON}" > "${ATTRS_FILE}"
aws_cli sqs set-queue-attributes \
  --queue-url "${QUEUE_URL}" \
  --attributes "file://${POLICY_FILE}" >/dev/null
aws_cli sqs set-queue-attributes \
  --queue-url "${QUEUE_URL}" \
  --attributes "file://${ATTRS_FILE}" >/dev/null

python3 - "${QUEUE_ARN}" "${PREFIX}" > "${NOTIFICATION_FILE}" <<'PY'
import json
import sys

queue_arn, prefix = sys.argv[1:3]
configuration = {
    "QueueConfigurations": [
        {
            "QueueArn": queue_arn,
            "Events": ["s3:ObjectCreated:*", "s3:ObjectRemoved:*"],
        }
    ]
}
if prefix:
    configuration["QueueConfigurations"][0]["Filter"] = {
        "Key": {"FilterRules": [{"Name": "prefix", "Value": prefix}]}
    }
print(json.dumps(configuration))
PY
aws_cli s3api put-bucket-notification-configuration \
  --bucket "${BUCKET}" \
  --notification-configuration "file://${NOTIFICATION_FILE}" >/dev/null
echo "SQS: cola '${SQS_QUEUE}' con DLQ '${SQS_DLQ}' y notificación S3 configurada."

# ------------------------------------------------------------
# DynamoDB
# ------------------------------------------------------------
if aws_cli dynamodb describe-table --table-name "${TABLE}" >/dev/null 2>&1; then
  HASH_KEY="$(aws_cli dynamodb describe-table --table-name "${TABLE}" \
    --query 'Table.KeySchema[?KeyType==`HASH`].AttributeName | [0]' \
    --output text)"
  if [[ "${HASH_KEY}" != "codigo" ]]; then
    COUNT="$(aws_cli dynamodb scan --table-name "${TABLE}" --select COUNT \
      --query 'Count' --output text)"
    if [[ "${COUNT}" == "0" ]]; then
      echo "DynamoDB: tabla '${TABLE}' con esquema antiguo y vacía; recreando."
      aws_cli dynamodb delete-table --table-name "${TABLE}" >/dev/null
      aws_cli dynamodb wait table-not-exists --table-name "${TABLE}" || true
    else
      echo "DynamoDB: la tabla '${TABLE}' tiene esquema antiguo y ${COUNT} registros." >&2
      echo "Migra los datos y recrea la tabla (PK codigo + SK lote)." >&2
      exit 1
    fi
  fi
fi

if aws_cli dynamodb describe-table --table-name "${TABLE}" >/dev/null 2>&1; then
  echo "DynamoDB: tabla '${TABLE}' ya existe."
else
  aws_cli dynamodb create-table \
    --table-name "${TABLE}" \
    --attribute-definitions \
      AttributeName=codigo,AttributeType=S \
      AttributeName=lote,AttributeType=S \
      AttributeName=producto,AttributeType=S \
      AttributeName=categoria,AttributeType=S \
    --key-schema \
      AttributeName=codigo,KeyType=HASH \
      AttributeName=lote,KeyType=RANGE \
    --global-secondary-indexes \
      '[{"IndexName":"producto-index","KeySchema":[{"AttributeName":"producto","KeyType":"HASH"}],"Projection":{"ProjectionType":"ALL"}},{"IndexName":"categoria-index","KeySchema":[{"AttributeName":"categoria","KeyType":"HASH"}],"Projection":{"ProjectionType":"ALL"}}]' \
    --billing-mode PAY_PER_REQUEST >/dev/null
  aws_cli dynamodb wait table-exists --table-name "${TABLE}" || true
  echo "DynamoDB: tabla '${TABLE}' creada con PK codigo + SK lote y GSIs producto-index y categoria-index."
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
put_param "/pharma/floci/documents-queue" "${SQS_QUEUE}"
put_param "/pharma/floci/documents-queue-url" "${QUEUE_URL}"
put_param "/pharma/floci/documents-dlq" "${SQS_DLQ}"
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
echo "  SQS:         ${QUEUE_URL} (DLQ: ${DLQ_URL})"
echo "  DynamoDB:    ${TABLE}"
echo "  OpenSearch:  ${OS_ENDPOINT}"
echo "  ElastiCache: ${CACHE_ENDPOINT}:${CACHE_PORT}"
