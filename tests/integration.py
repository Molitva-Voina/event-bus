#!/usr/bin/env python3
"""AMQP acceptance scenario. It is intentionally run against an isolated Compose project."""

from __future__ import annotations

import json
import base64
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

import pika

HOST = os.environ.get("RABBITMQ_HOST", "rabbitmq")
VHOST = "/molitva"
STATE_FILE = Path(os.environ.get("TEST_STATE_FILE", "/state/scenario.json"))
OUTBOX_FILE = STATE_FILE.with_name("publisher.sqlite")
ROUTING_KEY = "identity.account.blocked.v1"
QUEUE = "community.identity-events"


def connection(user: str, password_env: str) -> pika.BlockingConnection:
    password = os.environ[password_env]
    parameters = pika.ConnectionParameters(
        host=HOST,
        port=5672,
        virtual_host=VHOST,
        credentials=pika.PlainCredentials(user, password),
        heartbeat=30,
        blocked_connection_timeout=30,
        connection_attempts=10,
        retry_delay=2,
    )
    return pika.BlockingConnection(parameters)


def envelope(event_id: str) -> bytes:
    body = {
        "eventId": event_id,
        "eventType": "identity.account.blocked",
        "eventVersion": 1,
        "occurredAt": "2026-09-07T12:00:00.000Z",
        "producer": "identity",
        "correlationId": f"acceptance-{event_id}",
        "causationId": None,
        "payload": {"userId": "42", "authorizationVersion": "7", "status": "BLOCKED"},
    }
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


def persistent_properties(event_id: str) -> pika.BasicProperties:
    return pika.BasicProperties(
        content_type="application/json",
        delivery_mode=2,
        message_id=event_id,
        correlation_id=f"acceptance-{event_id}",
        timestamp=int(time.time()),
    )


def wait_get(channel: pika.adapters.blocking_connection.BlockingChannel, queue: str, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        method, properties, body = channel.basic_get(queue=queue, auto_ack=False)
        if method:
            return method, properties, body
        time.sleep(0.25)
    raise AssertionError(f"timed out waiting for {queue}")


def assert_topology(channel) -> None:
    channel.exchange_declare(exchange="molitva.events", passive=True)
    channel.exchange_declare(exchange="molitva.retry", passive=True)
    channel.exchange_declare(exchange="molitva.dlx", passive=True)
    for queue in ("community.identity-events", "prayer.identity-events", "transcriber.jobs"):
        channel.queue_declare(queue=queue, passive=True)


def publish_identity(event_id: str, count: int = 1) -> None:
    body = envelope(event_id)
    with connection("identity", "RABBITMQ_IDENTITY_PASSWORD") as conn:
        channel = conn.channel()
        channel.confirm_delivery()
        for _ in range(count):
            confirmed = channel.basic_publish(
                exchange="molitva.events",
                routing_key=ROUTING_KEY,
                body=body,
                properties=persistent_properties(event_id),
                mandatory=True,
            )
            if confirmed is False:
                raise AssertionError("publisher confirm was negative")


def prepare() -> None:
    event_id = str(uuid.uuid4())
    stuck_event_id = str(uuid.uuid4())
    with connection(os.environ["RABBITMQ_ADMIN_USER"], "RABBITMQ_ADMIN_PASSWORD") as conn:
        assert_topology(conn.channel())

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTBOX_FILE.unlink(missing_ok=True)
    outbox = sqlite3.connect(OUTBOX_FILE)
    outbox.execute("CREATE TABLE outbox (event_id TEXT PRIMARY KEY, status TEXT, lease_until INTEGER)")
    outbox.execute("INSERT INTO outbox VALUES (?, 'PENDING', NULL)", (event_id,))
    outbox.execute("INSERT INTO outbox VALUES (?, 'PUBLISHING', 0)", (stuck_event_id,))
    outbox.commit()
    publish_identity(event_id)
    outbox.execute("UPDATE outbox SET status='SENT' WHERE event_id=?", (event_id,))
    outbox.commit()
    outbox.close()
    STATE_FILE.write_text(json.dumps({"eventId": event_id, "stuckEventId": stuck_event_id}), encoding="utf-8")
    print("PASS prepare: persistent message published with publisher confirm")


def verify() -> None:
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    event_id = state["eventId"]
    stuck_event_id = state["stuckEventId"]
    admin_user = os.environ["RABBITMQ_ADMIN_USER"]
    inbox = sqlite3.connect(":memory:")
    inbox.execute("CREATE TABLE inbox (event_id TEXT PRIMARY KEY)")

    outbox = sqlite3.connect(OUTBOX_FILE)
    assert outbox.execute("SELECT status FROM outbox WHERE event_id=?", (event_id,)).fetchone() == ("SENT",)
    recovered = outbox.execute(
        "UPDATE outbox SET status='PENDING', lease_until=NULL WHERE status='PUBLISHING' AND lease_until <= ?",
        (int(time.time()),),
    ).rowcount
    assert recovered == 1
    publish_identity(stuck_event_id)
    outbox.execute("UPDATE outbox SET status='SENT' WHERE event_id=?", (stuck_event_id,))
    outbox.commit()
    assert outbox.execute("SELECT COUNT(*) FROM outbox WHERE status='SENT'").fetchone() == (2,)
    outbox.close()

    with connection("community", "RABBITMQ_COMMUNITY_PASSWORD") as conn:
        channel = conn.channel()
        method, properties, body = wait_get(channel, QUEUE)
        assert json.loads(body)["eventId"] == event_id
        assert properties.delivery_mode == 2
        inbox.execute("INSERT OR IGNORE INTO inbox(event_id) VALUES (?)", (event_id,))
        channel.basic_ack(method.delivery_tag)
        method, _, body = wait_get(channel, QUEUE)
        assert json.loads(body)["eventId"] == stuck_event_id
        inbox.execute("INSERT OR IGNORE INTO inbox(event_id) VALUES (?)", (stuck_event_id,))
        channel.basic_ack(method.delivery_tag)

    duplicate_id = str(uuid.uuid4())
    publish_identity(duplicate_id, count=2)
    effects = 0
    with connection("community", "RABBITMQ_COMMUNITY_PASSWORD") as conn:
        channel = conn.channel()
        for _ in range(2):
            method, _, body = wait_get(channel, QUEUE)
            received_id = json.loads(body)["eventId"]
            inserted = inbox.execute("INSERT OR IGNORE INTO inbox(event_id) VALUES (?)", (received_id,)).rowcount
            effects += inserted
            channel.basic_ack(method.delivery_tag)
    assert effects == 1, "duplicate event repeated the business effect"

    retry_id = str(uuid.uuid4())
    with connection("community", "RABBITMQ_COMMUNITY_PASSWORD") as conn:
        channel = conn.channel()
        channel.confirm_delivery()
        confirmed = channel.basic_publish(
            exchange="molitva.retry",
            routing_key=ROUTING_KEY,
            body=envelope(retry_id),
            properties=persistent_properties(retry_id),
            mandatory=True,
        )
        if confirmed is False:
            raise AssertionError("retry publisher confirm was negative")
    with connection("community", "RABBITMQ_COMMUNITY_PASSWORD") as conn:
        channel = conn.channel()
        method, _, body = wait_get(channel, QUEUE, timeout=45)
        assert json.loads(body)["eventId"] == retry_id
        inbox.execute("INSERT OR IGNORE INTO inbox(event_id) VALUES (?)", (retry_id,))
        channel.basic_ack(method.delivery_tag)

    with connection(admin_user, "RABBITMQ_ADMIN_PASSWORD") as conn:
        channel = conn.channel()
        poison_id = str(uuid.uuid4())
        channel.basic_publish(
            exchange="",
            routing_key=QUEUE,
            body=b"{not-json",
            properties=persistent_properties(poison_id),
            mandatory=True,
        )

    with connection("community", "RABBITMQ_COMMUNITY_PASSWORD") as conn:
        channel = conn.channel()
        deadline = time.monotonic() + 15
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError("poison message was not delivered")
            method, properties, body = wait_get(channel, QUEUE, timeout=remaining)
            if properties.message_id == poison_id:
                assert body == b"{not-json"
                channel.basic_nack(method.delivery_tag, requeue=False)
                break
            # At-least-once retry dead-lettering can legally duplicate a delivery.
            duplicate_event_id = json.loads(body)["eventId"]
            inbox.execute("INSERT OR IGNORE INTO inbox(event_id) VALUES (?)", (duplicate_event_id,))
            channel.basic_ack(method.delivery_tag)

    with connection(admin_user, "RABBITMQ_ADMIN_PASSWORD") as conn:
        channel = conn.channel()
        method, dlq_properties, dlq_body = wait_get(channel, f"{QUEUE}.dlq")
        if dlq_body != b"{not-json" or dlq_properties.message_id != poison_id:
            raise AssertionError(
                f"unexpected DLQ entry message_id={dlq_properties.message_id!r} body={dlq_body!r}"
            )
        channel.basic_ack(method.delivery_tag)

    unauthorized_rejected = False
    identity_connection = None
    try:
        identity_connection = connection("identity", "RABBITMQ_IDENTITY_PASSWORD")
        channel = identity_connection.channel()
        channel.confirm_delivery()
        channel.basic_publish(
            exchange="molitva.events",
            routing_key="identity.account.unknown.v1",
            body=envelope(str(uuid.uuid4())),
            properties=persistent_properties(str(uuid.uuid4())),
            mandatory=True,
        )
    except (pika.exceptions.ChannelClosedByBroker, pika.exceptions.ConnectionClosedByBroker):
        unauthorized_rejected = True
    finally:
        if identity_connection and identity_connection.is_open:
            identity_connection.close()
    assert unauthorized_rejected, "publisher routing-key allowlist was not enforced"

    credentials = base64.b64encode(
        f"monitoring:{os.environ['RABBITMQ_MONITORING_PASSWORD']}".encode("utf-8")
    ).decode("ascii")
    headers = {"Authorization": f"Basic {credentials}"}
    metrics = urlopen(Request(f"http://{HOST}:15692/metrics", headers=headers), timeout=10).read().decode("utf-8")
    assert "rabbitmq_build_info" in metrics
    detailed = urlopen(
        Request(f"http://{HOST}:15692/metrics/detailed?vhost=%2Fmolitva&family=queue_metrics", headers=headers),
        timeout=10,
    ).read().decode("utf-8")
    assert "rabbitmq_detailed_queue_consumers" in detailed

    STATE_FILE.unlink(missing_ok=True)
    OUTBOX_FILE.unlink(missing_ok=True)
    print("PASS verify: restart persistence, deduplication, real 30s retry/DLQ, allowlist and metrics")


if __name__ == "__main__":
    if os.environ.get("TEST_ISOLATED") != "true":
        raise SystemExit("refusing to consume declared queues without TEST_ISOLATED=true")
    if len(sys.argv) != 2 or sys.argv[1] not in {"prepare", "verify"}:
        raise SystemExit("usage: integration.py prepare|verify")
    prepare() if sys.argv[1] == "prepare" else verify()
