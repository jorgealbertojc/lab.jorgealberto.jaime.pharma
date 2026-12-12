#!/usr/bin/env bash
# Smoke test de Floci: S3 + SQS + DynamoDB + ElastiCache de ida y vuelta.
# Crea recursos temporales y los elimina siempre al terminar.
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

require_aws_cli

SUFFIX="$(date +%s)-$$"
BUCKET="pharma-smoke-${SUFFIX}"
TABLE="pharma-smoke-${SUFFIX}"
QUEUE="pharma-smoke-${SUFFIX}"
QUEUE_URL=""
TMP_FILE="$(mktemp)"
TMP_OUT="$(mktemp)"

cleanup() {
  aws_cli s3 rb "s3://${BUCKET}" --force >/dev/null 2>&1 || true
  aws_cli dynamodb delete-table --table-name "${TABLE}" >/dev/null 2>&1 || true
  if [[ -n "${QUEUE_URL}" ]]; then
    aws_cli sqs delete-queue --queue-url "${QUEUE_URL}" >/dev/null 2>&1 || true
  fi
  rm -f "${TMP_FILE}" "${TMP_OUT}"
}
trap cleanup EXIT

echo "=== Health ==="
curl -fsS "${AWS_ENDPOINT_URL}/_floci/health" >/dev/null
echo "Floci responde."

echo "=== S3 ==="
aws_cli s3 mb "s3://${BUCKET}" >/dev/null
printf 'floci-ok\n' > "${TMP_FILE}"
aws_cli s3 cp "${TMP_FILE}" "s3://${BUCKET}/smoke.txt" >/dev/null
aws_cli s3 cp "s3://${BUCKET}/smoke.txt" "${TMP_OUT}" >/dev/null
grep -q 'floci-ok' "${TMP_OUT}"
echo "S3 OK (${BUCKET})."

echo "=== SQS ==="
QUEUE_URL="$(aws_cli sqs create-queue \
  --queue-name "${QUEUE}" \
  --query 'QueueUrl' --output text)"
aws_cli sqs send-message \
  --queue-url "${QUEUE_URL}" \
  --message-body '{"event":"smoke","value":"floci-ok"}' >/dev/null
SQS_BODY="$(aws_cli sqs receive-message \
  --queue-url "${QUEUE_URL}" \
  --max-number-of-messages 1 \
  --wait-time-seconds 2 \
  --query 'Messages[0].Body' \
  --output text)"
[[ "${SQS_BODY}" == *'floci-ok'* ]]
echo "SQS OK (${QUEUE})."

echo "=== DynamoDB ==="
aws_cli dynamodb create-table \
  --table-name "${TABLE}" \
  --attribute-definitions AttributeName=pk,AttributeType=S \
  --key-schema AttributeName=pk,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST >/dev/null
aws_cli dynamodb put-item \
  --table-name "${TABLE}" \
  --item '{"pk":{"S":"demo"},"value":{"S":"floci-ok"}}' >/dev/null
VALUE="$(aws_cli dynamodb get-item \
  --table-name "${TABLE}" \
  --key '{"pk":{"S":"demo"}}' \
  --query 'Item.value.S' \
  --output text)"
[[ "${VALUE}" == "floci-ok" ]]
echo "DynamoDB OK (${TABLE})."

echo "=== ElastiCache ==="
CACHE_GROUP="${ELASTICACHE_REPLICATION_GROUP:-pharma-cache}"
CACHE_ENDPOINT="$(aws_cli elasticache describe-replication-groups \
  --replication-group-id "${CACHE_GROUP}" \
  --query 'ReplicationGroups[0].NodeGroups[0].PrimaryEndpoint.Address' \
  --output text)"
CACHE_PORT="$(aws_cli elasticache describe-replication-groups \
  --replication-group-id "${CACHE_GROUP}" \
  --query 'ReplicationGroups[0].NodeGroups[0].PrimaryEndpoint.Port' \
  --output text)"
[[ -n "${CACHE_ENDPOINT}" && "${CACHE_PORT}" != "None" ]]
cd "${ROOT_DIR}"
uv run --quiet python - "${CACHE_ENDPOINT}" "${CACHE_PORT}" <<'PY'
import sys

import redis

host, port = sys.argv[1], int(sys.argv[2])
client = redis.Redis(
    host=host,
    port=port,
    decode_responses=True,
    socket_connect_timeout=5,
)
assert client.ping() is True
client.set("floci:smoke", "floci-ok", ex=30)
assert client.get("floci:smoke") == "floci-ok"
client.delete("floci:smoke")
PY
echo "ElastiCache OK (${CACHE_GROUP} en ${CACHE_ENDPOINT}:${CACHE_PORT})."

echo "Smoke test completado."
