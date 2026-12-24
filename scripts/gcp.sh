#!/usr/bin/env bash
# Google Cloud kurulumu. Cloud Shell'de çalıştırın: gcloud, terraform, docker, kubectl ve helm orada hazırdır.
#   scripts/gcp.sh kur   altyapıyı ve platformu kurar (deneme kredisi harcanmaya başlar)
#   scripts/gcp.sh sil   HER ŞEYİ kalıcı olarak siler
set -euo pipefail
cd "$(dirname "$0")/.."
tf() { terraform -chdir=infra "$@"; }
out() { tf output -raw "$1"; }

[[ "${1:-}" =~ ^(kur|sil)$ ]] || { sed -n '2,5p' "$0"; exit 1; }
PROJECT=$(gcloud config get-value project 2>/dev/null)
[ -n "$PROJECT" ] || { echo "Önce proje seçin: gcloud config set project PROJE_KIMLIGI"; exit 1; }
BILLING=$(gcloud billing projects describe "$PROJECT" --format='value(billingAccountName)')
[ -n "$BILLING" ] || { echo "Bu projeye bağlı faturalama hesabı yok."; exit 1; }
export TF_VAR_project_id="$PROJECT" TF_VAR_billing_account="${BILLING#billingAccounts/}"
echo "Proje: $PROJECT"

if [ "$1" = sil ]; then
  # Traefik'in yük dengeleyicisi ve diski Terraform dışında açılır, önce onlar kaldırılır
  if gcloud container clusters get-credentials "$(out cluster)" --zone "$(out zone)"; then
    helm uninstall traefik -n traefik --wait || true
    kubectl delete namespace traefik --ignore-not-found --timeout=180s
  fi
  tf destroy
  exit
fi

gcloud services enable compute.googleapis.com container.googleapis.com sqladmin.googleapis.com \
  servicenetworking.googleapis.com artifactregistry.googleapis.com dns.googleapis.com \
  billingbudgets.googleapis.com cloudresourcemanager.googleapis.com iam.googleapis.com
tf init -input=false
tf apply

REGISTRY=$(out registry) HOST=$(out base_domain) TAG=$(git rev-parse --short HEAD)
gcloud auth configure-docker "${REGISTRY%%/*}" --quiet
for app in platform anket; do
  docker build -t "$REGISTRY/$app:$TAG" "$app"
  docker push "$REGISTRY/$app:$TAG"
done

gcloud container clusters get-credentials "$(out cluster)" --zone "$(out zone)"
helm repo add traefik https://traefik.github.io/charts --force-update
helm upgrade --install traefik traefik/traefik --version 43.3.1 -n traefik --create-namespace \
  -f k8s/traefik-values.yaml --set-string service.spec.loadBalancerIP="$(out ingress_ip)" --wait --timeout 5m

kubectl create namespace platform --dry-run=client -o yaml | kubectl apply -f -
kubectl create secret generic platform-gizli -n platform --dry-run=client -o yaml \
  --from-literal=DB_PASSWORD="$(out db_password)" --from-literal=ADMIN_TOKEN="$(out admin_token)" | kubectl apply -f -
kubectl create configmap platform-ayar -n platform --dry-run=client -o yaml \
  --from-literal=DB_HOST="$(out db_host)" --from-literal=DB_SSLMODE=require --from-literal=DB_EGRESS_CIDR="$(out db_host)/32" \
  --from-literal=TENANT_IMAGE="$REGISTRY/anket:$TAG" --from-literal=BASE_DOMAIN="$HOST" \
  --from-literal=PUBLIC_SCHEME=https --from-literal=CERT_RESOLVER=le \
  --from-literal=INGRESS_NAMESPACE=traefik --from-literal=INGRESS_PROBE_URL=https://traefik.traefik.svc | kubectl apply -f -
P=traefik.ingress.kubernetes.io/router
sed -e "s|__IMAGE__|$REGISTRY/platform:$TAG|; s|__HOST__|$HOST|" \
    -e "s|__ANNOTATIONS__|{$P.entrypoints: websecure, $P.tls: \"true\", $P.tls.certresolver: le}|" k8s/platform.yaml | kubectl apply -f -
kubectl rollout restart -n platform deploy/platform
kubectl rollout status -n platform deploy/platform --timeout=300s
# Pod hazır olsa da ingress yönlendirmesi birkaç saniye geç oturabilir: art arda üç yanıt beklenir
ok=0
for _ in $(seq 60); do
  if curl -fs -m 5 "https://$HOST/healthz" >/dev/null; then ok=$((ok + 1)); else ok=0; fi
  [ "$ok" -ge 3 ] && break
  sleep 5
done
[ "$ok" -ge 3 ] || { echo "https://$HOST yanıt vermedi. Sertifika için: kubectl logs -n traefik deploy/traefik"; exit 1; }
echo "Hazır: https://$HOST"
echo "Yönetici anahtarı: terraform -chdir=infra output -raw admin_token"
