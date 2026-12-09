#!/usr/bin/env bash
# Delete everything deploy.sh created. Usage: bash deploy/aws/destroy.sh
set -uo pipefail

APP="${APP_NAME:-llm-rag}"
REGION="${AWS_REGION:-us-east-1}"
ROLE="${APP}-lambda-role"

read -rp "Delete the ${APP} Lambda, its URL, image repo, role and stored key in ${REGION}? [y/N] " ok
[[ "$ok" == "y" ]] || exit 0

aws lambda delete-function-url-config --region "$REGION" --function-name "$APP" 2>/dev/null
aws lambda delete-function --region "$REGION" --function-name "$APP" && echo "Deleted function"
aws ecr delete-repository --region "$REGION" --repository-name "$APP" --force >/dev/null && echo "Deleted image repo"
aws iam delete-role-policy --role-name "$ROLE" --policy-name read-openai-key 2>/dev/null
aws iam detach-role-policy --role-name "$ROLE" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole 2>/dev/null
aws iam delete-role --role-name "$ROLE" && echo "Deleted role"
aws ssm delete-parameter --region "$REGION" --name "/${APP}/openai-api-key" && echo "Deleted stored key"
echo "Log group /aws/lambda/${APP} is kept; delete it in CloudWatch if you like."
