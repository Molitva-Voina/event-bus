# RabbitMQ operations runbook

All commands in this runbook target vhost `/molitva`. Never print secret files or
put passwords on a shared command line. Use a protected CLI config, interactive
prompt, workload identity or the deployment secret mechanism.

## Normal checks

Confirm node health, alarms, listeners, feature flags, queues and consumers:

```sh
rabbitmq-diagnostics -q ping
rabbitmq-diagnostics -q check_running
rabbitmq-diagnostics -q check_local_alarms
rabbitmq-diagnostics -s listeners
rabbitmqctl -p /molitva list_queues name type durable messages_ready messages_unacknowledged consumers policy
```

The bootstrap container is safe to run repeatedly and reconciles passwords and
permissions. Definitions import is idempotent for an unchanged topology.

## Backup

Back up three independent layers:

1. This repository: definitions, policies, schemas, configuration and runbook.
2. A current definitions export stored in the protected backup system. Exclude
   password hashes from portable exports; users are recreated from secret-manager
   values by `bootstrap-users.sh`.
3. Broker data volume. Use an application-consistent storage snapshot while the
   node is stopped, or a snapshot mechanism explicitly supported by the storage
   platform. A file copy of a live Mnesia/quorum directory is not a valid backup.

Record RabbitMQ version, node name (`rabbit@rabbitmq`), Erlang cookie reference,
volume identifier, snapshot timestamp and checksum. Encrypt backups and test a
restore at least quarterly. Topology backup does not preserve queued messages;
the data snapshot does.

## Restore to a clean environment

1. Isolate the target from producers and consumers.
2. Restore with the same exact RabbitMQ version, node name and Erlang cookie as
   the snapshot. Attach the restored data volume before first boot.
3. If restoring topology only, start with an empty volume; the mounted
   `definitions.json` recreates `/molitva`, exchanges, policies, bindings and
   queues. Run the bootstrap container to recreate service users.
4. Validate node health, feature flags, policy application, quorum queue state and
   every permission. Connect one test producer and consumer.
5. Re-enable consumers before producers. Watch redeliveries, confirms, DLQ and
   disk/memory alarms throughout backlog recovery.

Never merge two independent restored copies of the same node data.

## DLQ inspection and replay

1. Stop the fault source; do not purge anything.
2. Capture queue, event ID/type/version, routing key, `x-death`, timestamps and a
   sanitized validation/error code. Do not paste full payloads into tickets/logs.
3. Inspect a bounded sample in a protected environment. Validate it against the
   catalog schema and security rules. Quarantine messages containing forbidden
   data and follow the incident process.
4. Fix or explicitly approve a transform. Preserve `eventId` for the same domain
   fact so inbox deduplication remains effective. A corrected new fact gets a new
   ID and documented causation ID.
5. Replay in small rate-limited batches to `molitva.events` using the original
   valid routing key, persistent delivery, `mandatory=true` and confirms. Remove
   each source DLQ message only after the replay publish is confirmed.
6. Watch the target queue, consumer errors, retry queue and DLQ. Stop on any new
   validation or business failure and record counts before/after.

Purge requires a separate approved change record naming the exact queue, message
count, owner, reason and recovery impact. A wildcard or vhost-wide purge is never
an acceptable incident shortcut.

## Oldest message age

Publishers must set AMQP `timestamp`. The detailed Prometheus endpoint exposes
`rabbitmq_detailed_queue_head_message_timestamp`; the supplied alert covers retry
and DLQ queues. A missing timestamp is a client-contract defect and must be
reported using the producer metric/log, not guessed from payload contents.

## Broker unavailable

Check container status, health output, recent sanitized logs, storage attachment,
disk space and Erlang cookie permissions. Keep outbox workers retrying with jitter;
do not mark rows sent. Restore the existing volume or follow the clean restore
procedure. Do not create a second writable node with copied data.

## Working queue without a consumer

Identify the owning service from the queue name, check its readiness, connection
recovery and schema failure metrics, then restore at least one healthy consumer.
Do not attach a consumer from another service. Estimate drain time and throttle
producers only when queue limits or downstream capacity require it.

## Disk or memory alarm

An alarm blocks publishers by design. Stop nonessential publishing, find the
specific backlog, restore consumers or add capacity, and preserve data. Never
delete the data directory. For disk pressure, expand the volume or rate-limit
ingress; purge only through the approved purge procedure. For memory pressure,
verify the container limit matches the absolute watermark before tuning it.

## Blocked connection

Correlate blocked connections with disk/memory alarms and queue overflow. Confirm
publishers treat the blocked notification and confirm timeout as retryable and
keep outbox rows unsent. Fix the underlying pressure; do not disable flow control.

## Publisher confirm failure

Check unroutable returns, channel closure, permissions, exchange existence,
quorum availability and broker alarms. The outbox row remains pending. Repeated
unknown outcomes may create duplicates, which consumers must absorb through the
inbox.

## Repeated redeliveries

Inspect the owning consumer and `x-death`. Temporary failures go through the TTL
retry exchange; invalid/exhausted messages go to DLQ. An immediate requeue loop is
an incident and the consumer should be stopped until corrected.

## File descriptor pressure

Check connections/channels by service and detect connection-per-message bugs.
Close leaked clients, then adjust host/container `nofile` only with capacity
evidence. The Compose baseline sets 65536.

## Network partition or lost quorum

This Compose baseline is a single node and therefore does not claim cluster high
availability; there is no split brain to heal, and node loss stops quorum queues.
For a production multi-node extension, use an odd node count across failure
domains, preserve unique node data, and follow RabbitMQ quorum membership and
partition guidance. Never force two partitioned copies to accept writes or copy
Mnesia directories between nodes. Recover quorum first, then verify every queue.

## Credential and certificate rotation

For a replicated service, preferred password rotation is blue/green: create a
temporary service-scoped user with identical minimal permissions, deploy all
replicas onto it, verify connections, rotate the canonical user's secret, move
replicas back, then delete the temporary user. Record and time-bound the extra
account. Existing AMQP connections normally remain open after a password change,
but do not depend on that as the only availability mechanism.

For TLS, distribute a CA bundle trusting old and new chains first, deploy the new
broker certificate/key through the secret manager, restart one broker node at a
time in a real cluster, then remove old trust after all clients migrate. The
single-node Compose example has a restart window and must be scheduled.

## Upgrade

Read the official RabbitMQ upgrade and compatibility guides for both source and
target versions. Back up and restore-test first. Apply supported patch releases,
then one minor series at a time; never skip a required intermediate series. Check
feature flags before and after each step. Roll a multi-node cluster one node at a
time while quorum remains available. The exact image tag must be changed in both
Compose files and `definitions.json`, then the offline and AMQP acceptance tests
must pass before production rollout.

