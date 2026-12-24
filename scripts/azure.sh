#!/usr/bin/env bash
# Azure kurulumu. Azure Cloud Shell'de çalıştırın: az, terraform, kubectl ve helm orada hazırdır.
#   scripts/azure.sh kur   tüm altyapıyı ve platformu kurar (ücret işlemeye başlar)
#   scripts/azure.sh sil   HER ŞEYİ kalıcı olarak siler
set -euo pipefail
cd "$(dirname "$0")/.."
tf() { terraform -chdir=infra "$@"; }
out() { tf output -raw "$1"; }
export ARM_SUBSCRIPTION_ID="${ARM_SUBSCRIPTION_ID:-$(az account show --query id -o tsv)}"

case "${1:-}" in
  sil) tf destroy; exit ;;
  kur) ;;
  *) sed -n '2,5p' "$0"; exit 1 ;;
esac

[ -f infra/terraform.tfvars ] || { echo "Önce infra/terraform.tfvars.example dosyasını terraform.tfvars olarak kopyalayıp doldurun."; exit 1; }
for ns in Microsoft.ContainerService Microsoft.ContainerRegistry Microsoft.DBforPostgreSQL Microsoft.OperationalInsights Microsoft.OperationsManagement \
  Microsoft.Consumption Microsoft.Network Microsoft.Compute Microsoft.ManagedIdentity Microsoft.Insights; do
  az provider register -n "$ns" --wait
done
tf init -input=false
tf apply

RG=$(out resource_group) ACR=$(out acr_name) SERVER=$(out acr_server) HOST=$(out base_domain)
TAG=$(git rev-parse --short HEAD)
for app in platform anket; do
  # Docker varsa imaj yerelde derlenir; Cloud Shell'de Docker yoktur, derlemeyi ACR yapar
  if docker info >/dev/null 2>&1; then
    az acr login -n "$ACR"
    docker build -t "$SERVER/$app:$TAG" "$app"
    docker push "$SERVER/$app:$TAG"
  else
    az acr build -r "$ACR" -t "$app:$TAG" "$app"
  fi
done

az aks get-credentials -g "$RG" -n "$(out cluster)" --overwrite-existing
helm repo add traefik https://traefik.github.io/charts --force-update
helm upgrade --install traefik traefik/traefik --version 43.3.1 -n traefik --create-namespace -f k8s/traefik-values.yaml \
  --set-string service.annotations."service\.beta\.kubernetes\.io/azure-load-balancer-resource-group"="$RG" \
  --set-string service.annotations."service\.beta\.kubernetes\.io/azure-pip-name"=pip-ingress --wait

kubectl create namespace platform --dry-run=client -o yaml | kubectl apply -f -
kubectl create secret generic platform-gizli -n platform --dry-run=client -o yaml \
  --from-literal=DB_PASSWORD="$(out db_password)" --from-literal=ADMIN_TOKEN="$(out admin_token)" | kubectl apply -f -
kubectl create configmap platform-ayar -n platform --dry-run=client -o yaml \
  --from-literal=DB_HOST="$(out db_host)" --from-literal=DB_SSLMODE=require --from-literal=DB_EGRESS_CIDR="$(out db_cidr)" \
  --from-literal=TENANT_IMAGE="$SERVER/anket:$TAG" --from-literal=BASE_DOMAIN="$HOST" \
  --from-literal=PUBLIC_SCHEME=https --from-literal=CERT_RESOLVER=le \
  --from-literal=INGRESS_NAMESPACE=traefik --from-literal=INGRESS_PROBE_URL=https://traefik.traefik.svc | kubectl apply -f -
P=traefik.ingress.kubernetes.io/router
sed -e "s|__IMAGE__|$SERVER/platform:$TAG|; s|__HOST__|$HOST|" \
    -e "s|__ANNOTATIONS__|{$P.entrypoints: websecure, $P.tls: \"true\", $P.tls.certresolver: le}|" k8s/platform.yaml | kubectl apply -f -
kubectl rollout restart -n platform deploy/platform
kubectl rollout status -n platform deploy/platform --timeout=300s
# Pod hazır olsa da sertifika ve yönlendirme gecikebilir: art arda üç yanıt beklenir
ok=0
for _ in $(seq 60); do
  if curl -fs -m 5 "https://$HOST/healthz" >/dev/null; then ok=$((ok + 1)); else ok=0; fi
  [ "$ok" -ge 3 ] && break
  sleep 5
done
[ "$ok" -ge 3 ] || { echo "https://$HOST yanıt vermedi. Sertifika için: kubectl logs -n traefik deploy/traefik"; exit 1; }
echo "Hazır: https://$HOST"
echo "Yönetici anahtarı: terraform -chdir=infra output -raw admin_token"
