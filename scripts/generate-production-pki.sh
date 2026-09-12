#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

target="${1:-/opt/molitva/secrets/rabbitmq/pki}"
if [[ -e "$target/ca.key" || -e "$target/rabbitmq.key" ]]; then
  echo "Refusing to overwrite an existing CA/server key in $target" >&2
  exit 1
fi

mkdir -p "$target"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out "$target/ca.key"
openssl req -x509 -new -sha256 -days 3650 -key "$target/ca.key" \
  -subj '/CN=Molitva RabbitMQ CA' -out "$target/ca.crt"

cat >"$work/server.ext" <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:rabbitmq
EOF
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$target/rabbitmq.key"
openssl req -new -sha256 -key "$target/rabbitmq.key" -subj '/CN=rabbitmq' -out "$work/rabbitmq.csr"
openssl x509 -req -sha256 -days 825 -in "$work/rabbitmq.csr" -CA "$target/ca.crt" -CAkey "$target/ca.key" \
  -CAcreateserial -extfile "$work/server.ext" -out "$target/rabbitmq.crt"

cat >"$work/client.ext" <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=clientAuth
EOF

for service in identity content community prayer transcriber notifications monitoring; do
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$target/$service.key"
  openssl req -new -sha256 -key "$target/$service.key" -subj "/CN=$service" -out "$work/$service.csr"
  openssl x509 -req -sha256 -days 825 -in "$work/$service.csr" -CA "$target/ca.crt" -CAkey "$target/ca.key" \
    -CAcreateserial -extfile "$work/client.ext" -out "$target/$service.crt"
done

chmod 600 "$target"/*.key
chmod 644 "$target"/*.crt
echo "RabbitMQ production PKI created in $target"
