#!/bin/bash
# Run once on i7 after cluster is up.
set -e

NS=xnch-system

kubectl create secret generic postgres-secret -n $NS --dry-run=client -o yaml   --from-literal=password="${POSTGRES_PASSWORD:?}" | kubectl apply -f -

kubectl create secret generic xnch-secret -n $NS --dry-run=client -o yaml   --from-literal=postgres_password="${POSTGRES_PASSWORD:?}"   --from-literal=auth_secret="${XNCH_AUTH_SECRET:?}" | kubectl apply -f -

kubectl create secret generic langfuse-secret -n $NS --dry-run=client -o yaml   --from-literal=nextauth_secret="${LANGFUSE_NEXTAUTH_SECRET:?}"   --from-literal=salt="${LANGFUSE_SALT:?}" | kubectl apply -f -

kubectl create secret generic litellm-secret -n $NS --dry-run=client -o yaml   --from-literal=master_key="${LITELLM_MASTER_KEY:?}" | kubectl apply -f -

kubectl create secret generic huggingface-secret -n $NS --dry-run=client -o yaml   --from-literal=token=YOUR_HF_TOKEN_HERE | kubectl apply -f -

kubectl create secret generic zep-secret -n $NS --dry-run=client -o yaml   --from-literal=openai_api_key=YOUR_OPENAI_API_KEY_HERE | kubectl apply -f -

echo "All secrets created"
