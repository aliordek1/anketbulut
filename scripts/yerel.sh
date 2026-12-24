#!/usr/bin/env bash
# Yerel deneme kümesi: Docker içinde k3s. Kullanım: scripts/yerel.sh [kur|sil]
# Adres: http://localhost:8088  (kiracılar: http://<ad>.localhost:8088)
set -euo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash yolları çevirmesin
cd "$(dirname "$0")/.."
NAME=anketbulut-k3s
k() { docker exec -i "$NAME" kubectl "$@"; }

if [ "${1:-kur}" = sil ]; then docker rm -fv "$NAME"; exit; fi

docker image inspect postgres:16-alpine >/dev/null 2>&1 || docker pull -q postgres:16-alpine
docker build -q -t anketbulut/platform:dev platform &
docker build -q -t anketbulut/anket:dev anket &
wait
if ! docker inspect "$NAME" >/dev/null 2>&1; then
  docker run -d --name "$NAME" --privileged --tmpfs /run --tmpfs /var/run \
    -p 127.0.0.1:8088:80 rancher/k3s:v1.33.5-k3s1 server >/dev/null
else docker start "$NAME" >/dev/null; fi
until k get serviceaccount default >/dev/null 2>&1; do sleep 1; done
docker save anketbulut/platform:dev anketbulut/anket:dev postgres:16-alpine | docker exec -i "$NAME" ctr -n k8s.io images import - >/dev/null

if ! k get secret -n platform platform-gizli >/dev/null 2>&1; then
  DB_PW=$(openssl rand -hex 16)
  k create namespace platform --dry-run=client -o yaml | k apply -f -
  k apply -f - < k8s/postgres-yerel.yaml
  k create secret generic postgres-gizli -n veritabani --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 16)" --from-literal=PLATFORM_PASSWORD="$DB_PW"
  k create secret generic platform-gizli -n platform --from-literal=DB_PASSWORD="$DB_PW" --from-literal=ADMIN_TOKEN="$(openssl rand -hex 16)"
fi
k create configmap platform-ayar -n platform --dry-run=client -o yaml \
  --from-literal=DB_HOST=postgres.veritabani.svc.cluster.local --from-literal=DB_SSLMODE=disable \
  --from-literal=TENANT_IMAGE=anketbulut/anket:dev --from-literal=BASE_DOMAIN=localhost \
  --from-literal=PUBLIC_PORT=8088 --from-literal=SAMPLE_INTERVAL=15 | k apply -f -
sed -e 's|__IMAGE__|anketbulut/platform:dev|; s|__HOST__|localhost|; s|__ANNOTATIONS__|{}|' k8s/platform.yaml | k apply -f -
k rollout status -n veritabani deploy/postgres --timeout=120s
k rollout restart -n platform deploy/platform
k rollout status -n platform deploy/platform --timeout=120s
# Pod hazır olsa da ingress yönlendirmesi birkaç saniye geç oturabilir: art arda üç yanıt beklenir
ok=0
for _ in $(seq 60); do
  if curl -fs -m 5 -H "Host: localhost" http://127.0.0.1:8088/healthz >/dev/null; then ok=$((ok + 1)); else ok=0; fi
  [ "$ok" -ge 3 ] && break
  sleep 1
done
[ "$ok" -ge 3 ] || { echo "Platform adresi yanıt vermedi"; exit 1; }
echo "Hazır: http://localhost:8088"
echo "Yönetici anahtarı: docker exec $NAME kubectl get secret -n platform platform-gizli -o jsonpath='{.data.ADMIN_TOKEN}' | base64 -d"
