#!/usr/bin/env bash
# Build the images into the local Minikube / Docker Desktop cluster and deploy the whole stack.
#   ./scripts/k8s-deploy.sh                                   (run from the repository root)
#   REGISTRY=docker.arvancloud.ir/ ./scripts/k8s-deploy.sh    (pull base/infrastructure images through a mirror)
set -euo pipefail

SERVICES="user-service product-service order-service payment-service notification-service"
INFRA_IMAGES="postgres:16-alpine mongo:7 rabbitmq:3.13-management-alpine axllent/mailpit:v1.20 \
prom/prometheus:v2.54.1 prom/alertmanager:v0.27.0 grafana/grafana:11.2.0"
REGISTRY="${REGISTRY:-}"

for svc in $SERVICES; do
  docker build --build-arg "REGISTRY=$REGISTRY" -t "shop/$svc:latest" "./$svc"
  if command -v minikube >/dev/null 2>&1 && minikube status >/dev/null 2>&1; then
    minikube image load "shop/$svc:latest"
  fi
done

# With a mirror, pre-pull the infrastructure images and tag them with the names used in the manifests
# (Docker Desktop's Kubernetes shares the Docker image store, so the pods find them locally).
if [ -n "$REGISTRY" ]; then
  for img in $INFRA_IMAGES; do
    docker pull "$REGISTRY$img"
    docker tag "$REGISTRY$img" "$img"
  done
fi

kubectl kustomize k8s --load-restrictor=LoadRestrictionsNone | kubectl apply -f -
for svc in $SERVICES; do
  kubectl -n shop rollout status "deployment/$svc" --timeout=300s
done
kubectl -n shop get pods,svc,ingress,hpa
