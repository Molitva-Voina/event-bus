#!/usr/bin/env bash
set -euo pipefail

vhost='/molitva'
target_node="${RABBITMQ_TARGET_NODE:-rabbit@rabbitmq}"

read_secret() {
  local name="$1"
  local file_name="${name}_FILE"
  local value="${!name:-}"
  local file_path="${!file_name:-}"

  if [[ -n "$value" && -n "$file_path" ]]; then
    echo "Both $name and $file_name are set" >&2
    exit 1
  fi
  if [[ -n "$file_path" ]]; then
    [[ -r "$file_path" ]] || { echo "Secret file for $name is not readable" >&2; exit 1; }
    value="$(<"$file_path")"
  fi
  [[ -n "$value" ]] || { echo "Required secret $name is missing" >&2; exit 1; }
  printf -v "$name" '%s' "$value"
  export "$name"
}

read_secret RABBITMQ_ERLANG_COOKIE
read_secret RABBITMQ_ADMIN_PASSWORD
for service in IDENTITY CONTENT COMMUNITY PRAYER TRANSCRIBER NOTIFICATIONS MONITORING; do
  read_secret "RABBITMQ_${service}_PASSWORD"
done

ctl=(rabbitmqctl -q -n "$target_node")
for attempt in $(seq 1 60); do
  if rabbitmq-diagnostics -q -n "$target_node" ping >/dev/null 2>&1; then
    break
  fi
  if [[ "$attempt" == 60 ]]; then
    echo 'RabbitMQ did not become reachable before the bootstrap timeout' >&2
    exit 1
  fi
  sleep 2
done

run_ctl() {
  local attempt
  for attempt in $(seq 1 8); do
    if "${ctl[@]}" "$@" >/dev/null 2>&1; then
      sleep 1
      return 0
    fi
    sleep 2
  done
  case "$1" in
    set_permissions|set_topic_permissions)
      echo "rabbitmqctl $1 failed after retries for user ${4:-unknown}" >&2
      ;;
    set_user_tags|authenticate_user)
      echo "rabbitmqctl $1 failed after retries for user ${2:-unknown}" >&2
      ;;
    *)
      echo "rabbitmqctl operation failed after retries: $1" >&2
      ;;
  esac
  return 1
}

ensure_user() {
  local username="$1"
  local password="$2"
  local attempt
  for attempt in $(seq 1 8); do
    if "${ctl[@]}" add_user "$username" "$password" >/dev/null 2>&1 || \
       "${ctl[@]}" change_password "$username" "$password" >/dev/null 2>&1; then
      run_ctl authenticate_user "$username" "$password"
      run_ctl set_user_tags "$username"
      return 0
    fi
    sleep 2
  done
  echo "Failed to create or update RabbitMQ user $username" >&2
  return 1
}

admin_user="${RABBITMQ_ADMIN_USER:-molitva-admin}"
ensure_user "$admin_user" "$RABBITMQ_ADMIN_PASSWORD"
run_ctl set_user_tags "$admin_user" administrator

ensure_user identity "$RABBITMQ_IDENTITY_PASSWORD"
ensure_user content "$RABBITMQ_CONTENT_PASSWORD"
ensure_user community "$RABBITMQ_COMMUNITY_PASSWORD"
ensure_user prayer "$RABBITMQ_PRAYER_PASSWORD"
ensure_user transcriber "$RABBITMQ_TRANSCRIBER_PASSWORD"
ensure_user notifications "$RABBITMQ_NOTIFICATIONS_PASSWORD"
ensure_user monitoring "$RABBITMQ_MONITORING_PASSWORD"
run_ctl set_user_tags monitoring monitoring

# configure/write/read permissions are resource-name regular expressions.
run_ctl set_permissions -p "$vhost" identity '^$' '^molitva\.events$' '^$'
run_ctl set_permissions -p "$vhost" content '^$' '^molitva\.events$' '^$'
run_ctl set_permissions -p "$vhost" community '^community\.identity-events(\.retry\.30s|\.dlq)?$' '^(molitva\.events|molitva\.retry)$' '^community\.identity-events$'
run_ctl set_permissions -p "$vhost" prayer '^prayer\.identity-events(\.retry\.30s|\.dlq)?$' '^(molitva\.events|molitva\.retry)$' '^prayer\.identity-events$'
run_ctl set_permissions -p "$vhost" transcriber '^transcriber\.jobs(\.retry\.30s|\.dlq)?$' '^(molitva\.events|molitva\.retry)$' '^transcriber\.jobs$'
run_ctl set_permissions -p "$vhost" notifications '^$' '^$' '^$'
run_ctl set_permissions -p "$vhost" monitoring '^$' '^$' '.*'
run_ctl set_permissions -p "$vhost" "$admin_user" '.*' '.*' '.*'

# Topic permissions restrict routing keys; resource permissions alone cannot do it.
identity_keys='^identity\.(account\.(created|email-verified|blocked|deleted|unblocked)|profile\.avatar-changed)\.v1$'
community_identity_keys='^identity\.account\.(blocked|deleted|unblocked)\.v1$'
content_keys='^content\.item\.(published|updated|unpublished|deleted)\.v1$'
community_keys='^community\.(group\.(created|updated|deleted)|post\.(published|deleted))\.v1$'
prayer_keys='^prayer\.(session\.(scheduled|updated|started|cancelled|ended)|transcription\.requested)\.v1$'
prayer_inbound_keys='^(identity\.account\.(created|email-verified|blocked|deleted)|transcriber\.transcription\.(succeeded|failed))\.v1$'
transcriber_result_keys='^transcriber\.transcription\.(succeeded|failed)\.v1$'
transcriber_request_keys='^prayer\.transcription\.requested\.v1$'

run_ctl set_topic_permissions -p "$vhost" identity molitva.events "$identity_keys" '^$'
run_ctl set_topic_permissions -p "$vhost" content molitva.events "$content_keys" '^$'
run_ctl set_topic_permissions -p "$vhost" community molitva.events "$community_keys" "$community_identity_keys"
run_ctl set_topic_permissions -p "$vhost" community molitva.retry "$community_identity_keys" '^$'
run_ctl set_topic_permissions -p "$vhost" prayer molitva.events "$prayer_keys" "$prayer_inbound_keys"
run_ctl set_topic_permissions -p "$vhost" prayer molitva.retry "$prayer_inbound_keys" '^$'
run_ctl set_topic_permissions -p "$vhost" transcriber molitva.events "$transcriber_result_keys" "$transcriber_request_keys"
run_ctl set_topic_permissions -p "$vhost" transcriber molitva.retry "$transcriber_request_keys" '^$'
run_ctl set_topic_permissions -p "$vhost" notifications molitva.events '^$' '^$'
run_ctl set_topic_permissions -p "$vhost" notifications molitva.retry '^$' '^$'

for pair in \
  "${admin_user}:RABBITMQ_ADMIN_PASSWORD" \
  'identity:RABBITMQ_IDENTITY_PASSWORD' \
  'content:RABBITMQ_CONTENT_PASSWORD' \
  'community:RABBITMQ_COMMUNITY_PASSWORD' \
  'prayer:RABBITMQ_PRAYER_PASSWORD' \
  'transcriber:RABBITMQ_TRANSCRIBER_PASSWORD' \
  'notifications:RABBITMQ_NOTIFICATIONS_PASSWORD' \
  'monitoring:RABBITMQ_MONITORING_PASSWORD'; do
  username="${pair%%:*}"
  password_name="${pair#*:}"
  run_ctl authenticate_user "$username" "${!password_name}"
done

echo 'RabbitMQ service users and least-privilege permissions are up to date.'
