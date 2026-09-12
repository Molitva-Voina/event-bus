#!/usr/bin/env bash
set -euo pipefail

read_and_export() {
  local target_name="$1"
  local file_name="$2"
  local file_path="${!file_name:-}"
  [[ -n "$file_path" && -r "$file_path" ]] || {
    echo "Required secret file reference $file_name is missing or unreadable" >&2
    exit 1
  }
  local value
  value="$(<"$file_path")"
  [[ -n "$value" ]] || { echo "Secret file for $target_name is empty" >&2; exit 1; }
  printf -v "$target_name" '%s' "$value"
  export "$target_name"
}

read_and_export RABBITMQ_ERLANG_COOKIE MOLITVA_RABBITMQ_ERLANG_COOKIE_FILE
unset MOLITVA_RABBITMQ_ERLANG_COOKIE_FILE

tls_dir=/run/molitva-rabbitmq-tls
install -d -o rabbitmq -g rabbitmq -m 0700 "$tls_dir"
install -o rabbitmq -g rabbitmq -m 0644 /run/secrets/rabbitmq_tls_ca "$tls_dir/ca.crt"
install -o rabbitmq -g rabbitmq -m 0644 /run/secrets/rabbitmq_tls_cert "$tls_dir/rabbitmq.crt"
install -o rabbitmq -g rabbitmq -m 0600 /run/secrets/rabbitmq_tls_key "$tls_dir/rabbitmq.key"

exec /usr/local/bin/docker-entrypoint.sh rabbitmq-server
