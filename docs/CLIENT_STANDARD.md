# RabbitMQ client standard

This document is a transport contract. Service teams own their adapters and may
use different client libraries, but must preserve the behaviours below.

## Connection configuration

- Development: `amqp://<service>:<secret>@rabbitmq:5672/%2Fmolitva`.
- Production: `amqps://<service>:<secret>@rabbitmq:5671/%2Fmolitva`, server name
  verification enabled, CA/certificate/key loaded from the secret manager.
- Prefer one long-lived connection per process and a bounded publisher/consumer
  channel pool. Never open a connection for every message.
- Enable heartbeats, automatic topology-safe recovery, exponential backoff with
  jitter and a maximum retry interval. Make prefetch configurable.
- On shutdown, stop accepting work, cancel consumers, wait for in-flight local
  transactions and confirms, close channels, then close the connection.

## Publisher contract

1. In the same database transaction as the domain change, insert an outbox row
   containing a globally unique `eventId`, routing key and canonical envelope.
2. A leased worker validates the event against the exact catalog schema and the
   publisher allowlist. It must reject bodies over 1 MiB before opening a channel.
3. Publish to `molitva.events` with the catalog routing key and publisher
   confirms. Use `mandatory=true` only when the catalog declares at least one
   current consumer; catalogued future facts may intentionally have no binding.
   Set content type `application/json`, delivery mode `2`, AMQP
   `message_id=eventId`, `correlation_id`, and AMQP `timestamp` derived from
   `occurredAt`. The timestamp is required for oldest-message monitoring.
4. Mark the outbox row sent only after a positive broker confirm. A return,
   negative confirm, timeout or lost connection leaves it retryable.
5. Recover expired worker leases after restart and use bounded backoff with
   jitter. Never log the complete envelope or payload by default.

The credential name and envelope `producer` must agree. Broker topic permissions
enforce the catalog routing-key allowlist; client validation enforces body fields.

## Consumer contract

1. Consume only the queue owned by the service, with manual acknowledgements.
2. Validate content type, size, routing-key allowlist and the exact versioned JSON
   Schema before starting business work.
3. In one local transaction, insert `eventId` into an inbox table with a unique
   constraint and apply the business effect. A duplicate is a successful no-op.
4. ACK only after the transaction commits.
5. On a temporary failure, publish the unchanged persistent message and original
   routing key to `molitva.retry` with `mandatory=true` and confirms. ACK the
   original only after that confirm. The TTL queue returns it to
   `molitva.events` after 30 seconds.
6. Inspect `x-death` to enforce the attempt budget. Reject an invalid or exhausted
   message with `requeue=false`; the working-queue policy moves it to its final
   DLQ. Do not use immediate requeue loops.

Recommended inbox fields: `event_id` primary key, `event_type`, `event_version`,
`received_at`, `processed_at`, `result`, and a short sanitized error code. Keep the
inbox retention window longer than the maximum possible outbox replay window.

## Metrics and logs

Every adapter exposes publisher attempts/confirms/returns/failures, outbox depth
and oldest age, consumer deliveries/ACKs/failures, inbox duplicates, retry
publishes, DLQ decisions, reconnects and connection state. Propagate correlation
and trace context, but do not put identifiers in unbounded metric labels. Log
event ID, type, version and sanitized outcome; payload logging is opt-in and must
be redacted.

## Compatibility and ownership

Schemas and fixtures in this repository are shared specifications. A compatible
v1 change may only add optional fields. A required-field removal, rename or type
change requires v2 and a bounded dual-version migration. Do not make services
depend on a shared runtime package whose release would couple deployments.
