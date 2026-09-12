# Event Bus — отчет о реализации `tz.md`

Дата проверки: 2026-09-08.  
Статус инфраструктурного проекта: **PASS**.  
Тип проверки: offline validation + реальный Docker/AMQP acceptance на чистом
изолированном volume.

## 1. Итог

В пустом каталоге `event-bus` реализован самостоятельный RabbitMQ Event Bus без
HTTP API. Зафиксирован и фактически запущен официальный образ
`rabbitmq:4.3.5-management`. Созданы воспроизводимая topology, раздельные
credentials/permissions, TLS production example, каталог из 12 событий со
схемами, monitoring rules, client/migration/operations документация и
автоматические проверки.

Финальный acceptance прошел на реальных декларативных очередях. Он подтвердил
publisher confirm, сохранность persistent message после рестарта RabbitMQ,
восстановление просроченной outbox lease, inbox/deduplication, реальный retry с
TTL 30 секунд, final DLQ, запрет незарегистрированного routing key и доступность
обычных и detailed Prometheus metrics.

## 2. Реализованная инфраструктура

- `docker-compose.yml` для dev: Management UI и AMQP опубликованы только на
  `127.0.0.1`, Prometheus доступен только внутри Docker network.
- `docker-compose.production.example.yml`: plain AMQP отключен, AMQPS 5671 с
  обязательным client certificate, Management HTTPS 15671 привязан к отдельному
  IP административной сети, host ports отсутствуют.
- Секреты production передаются только через Docker secret files. Добавлен
  wrapper для официального entrypoint: актуальный образ отвергает устаревший
  `RABBITMQ_DEFAULT_PASS_FILE`, поэтому wrapper читает Erlang cookie из secret и
  передает поддерживаемую переменную процессу RabbitMQ.
- Persistent volume, `restart: unless-stopped`, `init`, `stop_grace_period: 2m`,
  resource limits/reservations, `nofile=65536`, log rotation и healthcheck из
  `ping`, `check_running`, `check_local_alarms`.
- Ограничение сообщения 1 MiB, абсолютный memory watermark и disk free limit
  (2 GB dev, 5 GB production).
- Включены `rabbitmq_management` и `rabbitmq_prometheus`.
- Для RabbitMQ 4.3 явно задан обязательный
  `definitions.import_backend = local_filesystem`; без него первый runtime test
  обнаружил и воспроизводимо показал boot failure.

## 3. Topology и доставка

- vhost `/molitva`;
- durable topic exchanges `molitva.events` и `molitva.retry`;
- durable direct exchange `molitva.dlx`;
- рабочие очереди `notifications.events`, `community.identity-events`,
  `prayer.identity-events`;
- для каждой рабочей очереди — собственная quorum retry queue `.retry.30s` и
  quorum final DLQ `.dlq`;
- 29 bindings, соответствующих consumer ownership и каталогу;
- политики `delivery-limit`, `max-length-bytes`, `overflow=reject-publish`,
  `dead-letter-strategy=at-least-once`;
- TTL retry возвращает исходный routing key в `molitva.events`; reject с
  `requeue=false` из рабочей очереди направляет сообщение в ее DLQ.

Во время теста at-least-once retry фактически выдал допустимый дубликат. Тестовый
consumer был исправлен на inbox/dedup до ACK: дубликат не повторил бизнес-эффект
и не был ошибочно отправлен в DLQ.

## 4. Учетные записи и безопасность

`scripts/bootstrap-users.sh` идемпотентно создает/обновляет:

- отдельного operational admin;
- `identity`, `content`, `community`, `prayer`, `notifications`;
- `monitoring` без configure/write, с read/metrics доступом.

Bootstrap повторяет временно неуспешные Khepri metadata operations, затем
проверяет каждый credential через `authenticate_user`. Resource permissions
ограничены собственными exchange/queues; topic permissions содержат exact
allowlist всех 12 routing keys. В acceptance публикация
`identity.account.unknown.v1` была отклонена брокером.

Пароли, cookie и сертификаты отсутствуют в tracked-конфигурации. Для dev
`scripts/new-dev-env.ps1` создает `.env` со случайными значениями; `.env` и
`secrets/*` исключены из Git. Полный payload по умолчанию логировать запрещено.

## 5. Каталог и клиентский контракт

- `catalog/events.json` описывает 12 routing keys, owner, consumers, transport и
  compatibility rules.
- `schemas/common/envelope.schema.json` фиксирует canonical envelope.
- В `schemas/v1` опубликованы 12 payload schemas. Payload закрыт через
  `additionalProperties: false`; в публичных Community events разрешена только
  visibility `public`; email/token/private text/presigned URL отсутствуют.
- Добавлены valid и invalid-secret fixtures.
- `docs/CLIENT_STANDARD.md` описывает transactional outbox, lease recovery,
  persistent mandatory publish, confirms, AMQP timestamp, manual ACK,
  inbox/dedup, retry/DLQ, backoff/jitter, graceful shutdown и безопасные метрики.
- `docs/MIGRATION.md` фиксирует consumer-first переход с текущих HTTP/HMAC sinks,
  bounded dual-publish и условия отключения старого транспорта.

## 6. Наблюдаемость и эксплуатация

- `monitoring/prometheus-scrape.yml`: обычный и bounded detailed scrape для
  `/molitva`.
- `monitoring/rabbitmq-alerts.yml`: 9 правил на broker down, отсутствие consumer,
  рост DLQ, возраст head message, disk/memory alarm, file descriptors, blocked
  connection, confirm backlog и redeliveries.
- `docs/RUNBOOK.md`: backup definitions/data, clean restore, безопасный DLQ replay,
  отдельное подтверждение purge, disk/memory alarms, blocked connections,
  confirms, redelivery loop, file descriptors, lost quorum/split brain,
  credential/certificate rotation и supported upgrade path.

Production secrets/certificates намеренно не создавались и не запускались.
Production Compose прошел синтаксическую проверку; TLS runtime должен проверяться
на deployment host с реальными secret-manager values. Monitoring snippets должны
быть подключены в отдельном проекте Monitoring при rollout.

## 7. Фактические проверки

### Offline validator

```text
OK: 5 validation groups; 12 events, 9 queues.
  - JSON syntax (18 files)
  - JSON Schema fixtures (offline subset)
  - JSON Schema structure (optional full engine unavailable)
  - topology/catalog consistency
  - security and production invariants
```

Windows PowerShell 5.1 и PowerShell 7 завершили `scripts/validate.ps1` с exit code
0. Python-файлы и оба Bash entrypoint разобраны без syntax errors.

### Compose и Prometheus

```text
dev_compose_exit=0
prod_compose_exit=0
test_compose_exit=0
SUCCESS: 9 Prometheus rules found
promtool_exit=0
```

### AMQP acceptance

Запущен `scripts/integration-test.ps1` с отдельным Compose project
`molitva-event-bus-acceptance`. Финальный результат:

```text
RabbitMQ service users and least-privilege permissions are up to date.
PASS prepare: persistent message published with publisher confirm
RabbitMQ service users and least-privilege permissions are up to date.
PASS verify: restart persistence, deduplication, real 30s retry/DLQ, allowlist and metrics
PASS: AMQP acceptance scenario completed.
```

Тестовый container и test-volume удалены. Контроль после проверки:
`test_volume_count=0`; оставшихся acceptance containers нет. Сгенерированный
локальный `.env` не выводился и остается gitignored.

## 8. Границы результата

Этот отдельный инфраструктурный проект готов к подключению сервисов. Изменения в
runtime-коде Identity/Content/Community/Prayer/Notifications и включение snippets
в репозиторий Monitoring являются следующими этапами межпроектного rollout,
описанными в `docs/MIGRATION.md`; они не подменялись фиктивным общим SDK и не
заявляются выполненными в этом отчете.

