# Molitva Event Bus

RabbitMQ infrastructure for asynchronous domain facts. This is not an HTTP
microservice: applications connect directly over AMQP 0-9-1 and retain HTTP for
synchronous queries, commands and sensitive Notifications deliveries.

`DOCKER` only selects application HTTP addressing. It never changes RabbitMQ transport: production clients always use AMQPS with CA verification and a client certificate.

The image is pinned to the official `rabbitmq:4.3.5-management` tag. That exact
tag was checked in the Docker Official Image catalog on 2026-09-07. Never replace
it with `latest`; upgrade through the runbook and rerun acceptance tests.

## What is included

- local Compose with AMQP and Management UI bound to `127.0.0.1`;
- production example with AMQPS/mTLS, HTTPS Management on a dedicated admin
  network address, Docker secrets, resource limits and no host-published ports;
- persistent volume, healthcheck, bounded graceful stop and log rotation;
- `/molitva`, durable exchanges, quorum work/retry/DLQ queues, bindings and
  policies imported from `rabbitmq/definitions.json`;
- seven service users reconciled from secrets with least-privilege resource and
  exact routing-key permissions;
- versioned event catalog, JSON Schemas and fixtures;
- Prometheus scrape/rule snippets and operational/client/migration runbooks;
- offline validator and an isolated AMQP restart/dedup/retry/DLQ test.

## Local start

Requirements: Docker with Compose v2 and PowerShell 7 (Python 3 only for the
offline validator).

```powershell
./scripts/new-dev-env.ps1
docker network inspect molitva-backend *> $null
if ($LASTEXITCODE -ne 0) { docker network create molitva-backend }
docker compose up -d --wait
docker compose ps
```

The bootstrap container exits with code 0 after creating/updating service users.
Running `docker compose run --rm rabbitmq-bootstrap` again is idempotent.

- AMQP: `amqp://127.0.0.1:5672/%2Fmolitva`
- Management UI: `http://127.0.0.1:15672`
- Prometheus with the monitoring user's Basic authentication, only on the shared
  Docker network: `http://rabbitmq:15692/metrics`

Use the credentials generated in `.env`; never paste them into source or logs.
Each service URL uses its own username. For example, Identity resolves to the
container DNS name in Compose:

```text
amqp://identity:<secret>@rabbitmq:5672/%2Fmolitva
```

## Topology

| Consumer  | Work queue                  | Retry queue                           | Final DLQ                       |
| --------- | --------------------------- | ------------------------------------- | ------------------------------- |
| Community | `community.identity-events` | `community.identity-events.retry.30s` | `community.identity-events.dlq` |
| Prayer    | `prayer.identity-events`    | `prayer.identity-events.retry.30s`    | `prayer.identity-events.dlq`    |
| Transcriber | `transcriber.jobs`        | `transcriber.jobs.retry.30s`           | `transcriber.jobs.dlq`          |

`molitva.events` and `molitva.retry` are topic exchanges;
`molitva.dlx` is the final direct dead-letter exchange. All queues are durable
quorum queues. Work and retry queues use at-least-once dead-lettering,
`reject-publish`, size limits and a delivery limit. A temporary failure is
republished with confirm to `molitva.retry`; TTL returns it to the work exchange.
An invalid or exhausted message is rejected from the work queue to its DLQ.

Queue names belong to consumers. Add a queue only with a real consumer owner,
catalog bindings, permissions, monitoring and a runbook update.
Notifications receives explicit, authenticated HTTP delivery commands because a
domain fact alone does not contain a recipient or a template request. Events with
an empty `consumers` list remain catalogued for future integrations but are not
routed to a placeholder queue.

## Permissions

| User            | Publish                                                 | Consume/configure       |
| --------------- | ------------------------------------------------------- | ----------------------- |
| `identity`      | six catalogued Identity keys                            | none                    |
| `content`       | four catalogued `content.item.*.v1` keys                | none                    |
| `community`     | five Community keys; three Identity state keys to retry | own Identity work queue |
| `prayer`        | session facts and transcription requests; inbound events to retry | own event work queue |
| `transcriber`   | transcription success/failure; requests to retry         | own job work queue      |
| `notifications` | none (reserved credential)                              | none                    |
| `monitoring`    | none                                                    | read/metrics only       |

The operational admin is separate and is not an application credential. Topic
permissions prevent a credential from publishing an unregistered routing key;
JSON Schema and producer checks remain mandatory because RabbitMQ does not inspect
the JSON body.

## Catalog and client integration

The source of truth is `catalog/events.json`; schemas live under `schemas/v1`.
Routing key is `<eventType>.v<eventVersion>`, while envelope `eventType` has no
version suffix. Compatible additions are optional fields only; breaking changes
get a new version.

Read `docs/CLIENT_STANDARD.md` before implementing an adapter. It defines outbox,
confirms, required AMQP properties, inbox/deduplication, manual ACK, retry and
shutdown behaviour. `docs/MIGRATION.md` describes replacement of the existing
HTTP/HMAC event paths without moving sensitive commands onto RabbitMQ.

## Production deployment

`docker-compose.production.example.yml` is an example, not a secret store. Supply
the file paths from `.env.production.example` through deployment automation.
Create the two external networks with controlled subnets; `RABBITMQ_MANAGEMENT_IP`
must be an address in the admin subnet. Firewall that subnet so only operators can
reach HTTPS port 15671. AMQPS 5671 and Prometheus 15692 stay on internal networks;
no port is published on the host.

```sh
docker network create molitva-backend
docker network create --subnet 172.30.10.0/24 molitva-admin
docker compose --env-file /protected/event-bus.env \
  -f docker-compose.production.example.yml up -d --wait
```

The example enforces client certificates for AMQPS and Management HTTPS. Replace
the single-node baseline with an odd-node RabbitMQ cluster across failure domains
when infrastructure HA is required; a single node with quorum queues improves
storage semantics but does not provide node-failure availability.

## Monitoring

Merge `monitoring/prometheus-scrape.yml` and
`monitoring/rabbitmq-alerts.yml` into the Monitoring project. The normal endpoint
covers node, cluster, connections, channels, rates, alarms, disk, memory and file
descriptors. The bounded detailed endpoint adds work/retry/DLQ depth, unacked,
consumer count, redeliveries, publish rates and head-message timestamp.

## Validation

Offline validation needs no broker or network:

```powershell
python ./scripts/validate.py
# or
./scripts/validate.ps1
```

The isolated acceptance test builds a small Pika client, starts its own Compose
project and volume, publishes with confirms, restarts RabbitMQ, verifies message
persistence, applies an inbox-style duplicate guard, exercises delayed retry and
checks poison-message DLQ routing. Its test volume is removed on completion:

```powershell
./scripts/integration-test.ps1
```

Use `-KeepRunning` only for investigation. The runbook in `docs/RUNBOOK.md` covers
backup/restore, DLQ replay, purge approval, alarms, network partitions, credential
rotation and supported upgrades.

## References

- https://hub.docker.com/_/rabbitmq/tags
- https://www.rabbitmq.com/docs/quorum-queues
- https://www.rabbitmq.com/docs/dlx
- https://www.rabbitmq.com/docs/prometheus
- https://www.rabbitmq.com/docs/upgrade
