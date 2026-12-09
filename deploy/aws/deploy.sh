#!/usr/bin/env bash
# Deploy the app to AWS Lambda (container image) with a public Function URL.
#
#   ECR              stores the Docker image
#   Lambda           runs it (scales to zero: no cost when idle)
#   Function URL     public HTTPS link
#   SSM Parameter    stores the OpenAI key (encrypted, free tier)
#   IAM role         lets Lambda read that one parameter and write logs
#
# Usage (from the project root):  bash deploy/aws/deploy.sh
# Re-run it after code changes: it updates what already exists.
set -euo pipefail

APP="${APP_NAME:-llm-rag}"
REGION="${AWS_REGION:-us-east-1}"
PARAM="/${APP}/openai-api-key"
ROLE="${APP}-lambda-role"
MEMORY_MB=2048          # the FAISS index needs ~1 GB once loaded
TIMEOUT_S=60
MAX_CONCURRENCY=2       # caps parallel copies, and so caps spend

cd "$(dirname "$0")/../.."
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REPO="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com/${APP}"
TAG=$(date +%Y%m%d-%H%M%S)
echo "Account ${ACCOUNT}, region ${REGION}"

for f in data/olist.db index/faiss_reviews/index.faiss; do
  [[ -f "$f" ]] || { echo "Missing $f: build the data first (see README)."; exit 1; }
done

# ---- 1. OpenAI key -> SSM Parameter Store (asked once, never printed) ----
if ! aws ssm get-parameter --region "$REGION" --name "$PARAM" >/dev/null 2>&1; then
  read -rsp "OpenAI API key (input hidden): " KEY; echo
  aws ssm put-parameter --region "$REGION" --name "$PARAM" --type SecureString \
    --value "$KEY" >/dev/null
  unset KEY
  echo "Stored key in SSM parameter ${PARAM}"
fi
PARAM_ARN="arn:aws:ssm:${REGION}:${ACCOUNT}:parameter${PARAM}"

# ---- 2. Build and push the image to ECR ----
aws ecr describe-repositories --region "$REGION" --repository-names "$APP" >/dev/null 2>&1 \
  || aws ecr create-repository --region "$REGION" --repository-name "$APP" >/dev/null
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com"

# arm64 = AWS Graviton: ~20% cheaper per second than x86, and native on Apple Silicon.
# --provenance=false: Lambda rejects the multi-manifest images buildx makes by default.
docker build --platform linux/arm64 --provenance=false -t "${REPO}:${TAG}" .
docker push "${REPO}:${TAG}"

# ---- 3. IAM role for the function ----
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"},
                   "Action": "sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" \
    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  echo "Created role ${ROLE}; waiting for it to propagate..."
  sleep 10
fi
# Least privilege: read exactly one parameter, decrypt only through SSM
aws iam put-role-policy --role-name "$ROLE" --policy-name read-openai-key --policy-document "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [
    {\"Effect\": \"Allow\", \"Action\": \"ssm:GetParameter\", \"Resource\": \"${PARAM_ARN}\"},
    {\"Effect\": \"Allow\", \"Action\": \"kms:Decrypt\", \"Resource\": \"*\",
     \"Condition\": {\"StringEquals\": {\"kms:ViaService\": \"ssm.${REGION}.amazonaws.com\"}}}
  ]}"
ROLE_ARN=$(aws iam get-role --role-name "$ROLE" --query Role.Arn --output text)

# ---- 4. Create or update the Lambda function ----
ENV="Variables={OPENAI_KEY_PARAM=${PARAM},RATE_LIMIT_PER_HOUR=20,DAILY_QUESTION_LIMIT=300}"
if aws lambda get-function --region "$REGION" --function-name "$APP" >/dev/null 2>&1; then
  aws lambda update-function-code --region "$REGION" --function-name "$APP" \
    --image-uri "${REPO}:${TAG}" >/dev/null
  aws lambda wait function-updated-v2 --region "$REGION" --function-name "$APP"
  aws lambda update-function-configuration --region "$REGION" --function-name "$APP" \
    --memory-size "$MEMORY_MB" --timeout "$TIMEOUT_S" --environment "$ENV" >/dev/null
  aws lambda wait function-updated-v2 --region "$REGION" --function-name "$APP"
  echo "Updated function ${APP}"
else
  aws lambda create-function --region "$REGION" --function-name "$APP" \
    --package-type Image --code "ImageUri=${REPO}:${TAG}" --role "$ROLE_ARN" \
    --architectures arm64 --memory-size "$MEMORY_MB" --timeout "$TIMEOUT_S" \
    --environment "$ENV" >/dev/null
  aws lambda wait function-active-v2 --region "$REGION" --function-name "$APP"
  echo "Created function ${APP}"
fi

# New accounts may not allow reserved concurrency (their total limit is 10)
aws lambda put-function-concurrency --region "$REGION" --function-name "$APP" \
  --reserved-concurrent-executions "$MAX_CONCURRENCY" >/dev/null 2>&1 \
  || echo "Note: couldn't reserve concurrency (common on new accounts). Rely on the OpenAI budget cap."

# ---- 5. Public HTTPS URL ----
if ! aws lambda get-function-url-config --region "$REGION" --function-name "$APP" >/dev/null 2>&1; then
  aws lambda create-function-url-config --region "$REGION" --function-name "$APP" \
    --auth-type NONE >/dev/null
  aws lambda add-permission --region "$REGION" --function-name "$APP" \
    --statement-id public-url --action lambda:InvokeFunctionUrl \
    --principal "*" --function-url-auth-type NONE >/dev/null
  # Newer accounts also require InvokeFunction, limited to calls through the URL
  aws lambda add-permission --region "$REGION" --function-name "$APP" \
    --statement-id public-url-invoke --action lambda:InvokeFunction \
    --principal "*" --invoked-via-function-url >/dev/null 2>&1 || true
fi
URL=$(aws lambda get-function-url-config --region "$REGION" --function-name "$APP" \
  --query FunctionUrl --output text)

echo
echo "Deployed: ${URL}"
echo "The first request after idle takes ~10-20 s (cold start: loading the image and index)."
echo "Check:    curl ${URL}api/health"
