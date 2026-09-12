#!/usr/bin/env python3
"""Offline validation of Event Bus configuration, topology, catalog and schemas."""

from __future__ import annotations

import json
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
errors: list[str] = []
checks: list[str] = []


def fail(message: str) -> None:
    errors.append(message)


def ok(message: str) -> None:
    checks.append(message)


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # diagnostic boundary
        fail(f"{path.relative_to(ROOT)}: invalid JSON: {exc}")
        return None


def validate_value(value: Any, schema: dict[str, Any], location: str) -> list[str]:
    """Validate the JSON Schema subset used by the checked-in fixtures."""
    result: list[str] = []
    if "const" in schema and value != schema["const"]:
        result.append(f"{location}: expected constant {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        result.append(f"{location}: value is outside enum")

    expected_type = schema.get("type")
    allowed_types = expected_type if isinstance(expected_type, list) else [expected_type]
    type_matches = {
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "string": lambda item: isinstance(item, str),
        "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
        "null": lambda item: item is None,
    }
    if expected_type and not any(type_matches.get(kind, lambda _: True)(value) for kind in allowed_types):
        return result + [f"{location}: wrong type"]

    if isinstance(value, dict):
        required = set(schema.get("required", []))
        properties = schema.get("properties", {})
        for name in sorted(required - value.keys()):
            result.append(f"{location}: missing {name}")
        if schema.get("additionalProperties") is False:
            for name in sorted(value.keys() - properties.keys()):
                result.append(f"{location}: undeclared property {name}")
        for name, child in value.items():
            if name in properties:
                result.extend(validate_value(child, properties[name], f"{location}.{name}"))

    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            result.append(f"{location}: shorter than minLength")
        if len(value) > schema.get("maxLength", sys.maxsize):
            result.append(f"{location}: longer than maxLength")
        if schema.get("pattern") and not re.fullmatch(schema["pattern"], value):
            result.append(f"{location}: pattern mismatch")
        if schema.get("format") == "uuid":
            try:
                uuid.UUID(value)
            except ValueError:
                result.append(f"{location}: invalid UUID")
        if schema.get("format") == "date-time":
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                result.append(f"{location}: invalid date-time")
    if isinstance(value, int) and not isinstance(value, bool) and value < schema.get("minimum", value):
        result.append(f"{location}: below minimum")
    return result


json_files = sorted(ROOT.glob("**/*.json"))
documents = {path: load_json(path) for path in json_files}
if all(value is not None for value in documents.values()):
    ok(f"JSON syntax ({len(json_files)} files)")

definitions_path = ROOT / "rabbitmq" / "definitions.json"
definitions = documents.get(definitions_path) or {}
catalog_path = ROOT / "catalog" / "events.json"
catalog = documents.get(catalog_path) or {}

if any(key in definitions for key in ("users", "permissions", "topic_permissions")):
    fail("definitions.json must not contain users, permissions or credentials")

vhosts = {item.get("name") for item in definitions.get("vhosts", [])}
if vhosts != {"/molitva"}:
    fail(f"expected only vhost /molitva, got {sorted(vhosts)}")

exchange_by_name = {item.get("name"): item for item in definitions.get("exchanges", [])}
for name, exchange_type in (("molitva.events", "topic"), ("molitva.retry", "topic"), ("molitva.dlx", "direct")):
    exchange = exchange_by_name.get(name)
    if not exchange or exchange.get("type") != exchange_type or exchange.get("durable") is not True:
        fail(f"exchange {name} must be durable {exchange_type}")

queue_by_name = {item.get("name"): item for item in definitions.get("queues", [])}
main_queues = {
    "community": ["community.identity-events"],
    "prayer": ["prayer.identity-events"],
    "transcriber": ["transcriber.jobs"],
}
for queue in (name for queues in main_queues.values() for name in queues):
    expected = (queue, f"{queue}.retry.30s", f"{queue}.dlq")
    for name in expected:
        item = queue_by_name.get(name)
        if not item:
            fail(f"missing queue {name}")
        elif not item.get("durable") or item.get("arguments", {}).get("x-queue-type") != "quorum":
            fail(f"queue {name} must be durable quorum")

policy_by_name = {item.get("name"): item for item in definitions.get("policies", [])}
for consumer in main_queues:
    policy = policy_by_name.get(f"{consumer}-main-safety", {}).get("definition", {})
    expected = {
        "dead-letter-exchange": "molitva.dlx",
        "dead-letter-strategy": "at-least-once",
        "overflow": "reject-publish",
    }
    for key, value in expected.items():
        if policy.get(key) != value:
            fail(f"{consumer}-main-safety must set {key}={value}")
    if not isinstance(policy.get("delivery-limit"), int) or policy.get("delivery-limit", 0) < 1:
        fail(f"{consumer}-main-safety needs a positive delivery-limit")
    if not isinstance(policy.get("max-length-bytes"), int):
        fail(f"{consumer}-main-safety needs max-length-bytes")

retry_policy = policy_by_name.get("retry-30s", {}).get("definition", {})
if retry_policy.get("message-ttl") != 30000 or retry_policy.get("dead-letter-exchange") != "molitva.events":
    fail("retry-30s policy must wait 30000 ms and dead-letter back to molitva.events")
if retry_policy.get("dead-letter-strategy") != "at-least-once" or retry_policy.get("overflow") != "reject-publish":
    fail("retry-30s policy must use safe quorum dead-lettering")

bindings = {
    (item.get("source"), item.get("destination"), item.get("routing_key"))
    for item in definitions.get("bindings", [])
}
for queue in (name for queues in main_queues.values() for name in queues):
    if ("molitva.dlx", f"{queue}.dlq", f"{queue}.dlq") not in bindings:
        fail(f"missing final DLQ binding for {queue}")

routing_key_re = re.compile(r"^[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)+\.v[1-9][0-9]*$")
seen_routing_keys: set[str] = set()
seen_schema_paths: set[Path] = set()
for event in catalog.get("events", []):
    routing_key = event.get("routingKey", "")
    event_type = event.get("eventType", "")
    version = event.get("version")
    owner = event.get("owner")
    if not routing_key_re.fullmatch(routing_key):
        fail(f"invalid routing key: {routing_key}")
    if routing_key != f"{event_type}.v{version}":
        fail(f"routing key/version mismatch: {routing_key}")
    if event_type.split(".", 1)[0] != owner:
        fail(f"event owner mismatch: {routing_key}")
    if routing_key in seen_routing_keys:
        fail(f"duplicate catalog routing key: {routing_key}")
    seen_routing_keys.add(routing_key)

    schema_path = (catalog_path.parent / event.get("schema", "")).resolve()
    seen_schema_paths.add(schema_path)
    if not schema_path.is_relative_to(ROOT) or not schema_path.is_file():
        fail(f"schema does not exist for {routing_key}: {schema_path}")
    else:
        schema = documents.get(schema_path) or {}
        constrained = schema.get("allOf", [{}, {}])[1].get("properties", {}) if len(schema.get("allOf", [])) > 1 else {}
        if constrained.get("eventType", {}).get("const") != event_type:
            fail(f"schema eventType mismatch for {routing_key}")
        if constrained.get("eventVersion", {}).get("const") != version:
            fail(f"schema eventVersion mismatch for {routing_key}")
        if constrained.get("producer", {}).get("const") != owner:
            fail(f"schema producer mismatch for {routing_key}")

    for consumer in event.get("consumers", []):
        queues = main_queues.get(consumer)
        if not queues:
            fail(f"unknown consumer {consumer} for {routing_key}")
        elif not any(("molitva.events", queue, routing_key) in bindings for queue in queues):
            fail(f"catalog event {routing_key} is not bound to a queue owned by {consumer}")

schema_event_files = set((ROOT / "schemas" / "v1").glob("*.schema.json"))
if schema_event_files != seen_schema_paths:
    missing = schema_event_files - seen_schema_paths
    extra = seen_schema_paths - schema_event_files
    if missing:
        fail("schemas absent from catalog: " + ", ".join(sorted(path.name for path in missing)))
    if extra:
        fail("catalog references unexpected schemas: " + ", ".join(sorted(path.name for path in extra)))

for path in schema_event_files:
    schema = documents.get(path) or {}
    payload = schema.get("$defs", {}).get("payload", {})
    if payload.get("additionalProperties") is not False:
        fail(f"{path.name}: payload must reject undeclared fields")
    property_names = {name.lower() for name in payload.get("properties", {})}
    forbidden = {"password", "accesstoken", "refreshtoken", "token", "secret", "servicejwt", "presignedurl", "smtpcredentials"}
    if property_names & forbidden:
        fail(f"{path.name}: forbidden sensitive payload property")

for compose_name in ("docker-compose.yml", "docker-compose.production.example.yml"):
    text = (ROOT / compose_name).read_text(encoding="utf-8")
    if text.count("rabbitmq:4.3.5-management") != 2:
        fail(f"{compose_name}: every RabbitMQ service must use exact image rabbitmq:4.3.5-management")
    if re.search(r"rabbitmq:(?:latest|management)(?:\s|$)", text):
        fail(f"{compose_name}: floating RabbitMQ image tag is forbidden")

production_compose = (ROOT / "docker-compose.production.example.yml").read_text(encoding="utf-8")
if re.search(r"(?m)^\s+ports:\s*$", production_compose):
    fail("production compose must not publish host ports")
for deprecated in ("RABBITMQ_DEFAULT_PASS_FILE:", "RABBITMQ_DEFAULT_USER_FILE:"):
    if re.search(rf"(?m)^\s+{re.escape(deprecated)}", production_compose):
        fail(f"production compose uses an environment variable rejected by the official image: {deprecated[:-1]}")
production_config = (ROOT / "rabbitmq" / "rabbitmq.production.conf").read_text(encoding="utf-8")
for required in ("listeners.tcp = none", "listeners.ssl.default = 5671", "ssl_options.verify = verify_peer"):
    if required not in production_config:
        fail(f"production RabbitMQ config missing: {required}")
for config_name in ("rabbitmq.conf", "rabbitmq.production.conf"):
    config_text = (ROOT / "rabbitmq" / config_name).read_text(encoding="utf-8")
    if "definitions.import_backend = local_filesystem" not in config_text:
        fail(f"{config_name}: RabbitMQ 4.3 requires the local definitions import backend")

bootstrap = (ROOT / "scripts" / "bootstrap-users.sh").read_text(encoding="utf-8")
for username in ("identity", "content", "community", "prayer", "transcriber", "notifications", "monitoring"):
    if f"ensure_user {username} " not in bootstrap:
        fail(f"bootstrap does not provision {username}")
if 'set_user_tags "$admin_user" administrator' not in bootstrap:
    fail("bootstrap does not provision a separate administrator")
if "set_user_tags monitoring monitoring" not in bootstrap:
    fail("bootstrap does not grant the monitoring tag required by authenticated Prometheus")

common_schema = documents.get(ROOT / "schemas" / "common" / "envelope.schema.json") or {}
catalog_by_type = {(event["eventType"], event["version"]): event for event in catalog.get("events", [])}
for fixture in (ROOT / "tests" / "fixtures").glob("*.json"):
    instance = documents.get(fixture)
    if not instance:
        continue
    event = catalog_by_type.get((instance.get("eventType"), instance.get("eventVersion")))
    if not event:
        fail(f"fixture has no catalog entry: {fixture.name}")
        continue
    event_schema = documents[(catalog_path.parent / event["schema"]).resolve()]
    constraints = event_schema["allOf"][1]["properties"]
    fixture_errors = validate_value(instance, common_schema, "$")
    for name in ("eventType", "eventVersion", "producer"):
        fixture_errors.extend(validate_value(instance.get(name), constraints[name], f"$.{name}"))
    fixture_errors.extend(validate_value(instance.get("payload"), event_schema["$defs"]["payload"], "$.payload"))
    expected_invalid = ".invalid-" in fixture.name
    if expected_invalid and not fixture_errors:
        fail(f"invalid fixture unexpectedly accepted: {fixture.name}")
    if not expected_invalid and fixture_errors:
        fail(f"valid fixture rejected: {fixture.name}: {fixture_errors[0]}")
ok("JSON Schema fixtures (offline subset)")

try:
    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource

    resources = []
    for path in (ROOT / "schemas").glob("**/*.json"):
        schema = documents.get(path)
        if schema and schema.get("$id"):
            resources.append((schema["$id"], Resource.from_contents(schema)))
    registry = Registry().with_resources(resources)
    for fixture in (ROOT / "tests" / "fixtures").glob("*.json"):
        instance = documents.get(fixture)
        if not instance:
            continue
        event = catalog_by_type.get((instance.get("eventType"), instance.get("eventVersion")))
        if not event:
            fail(f"fixture has no catalog entry: {fixture.name}")
            continue
        schema_path = (catalog_path.parent / event["schema"]).resolve()
        validator = Draft202012Validator(documents[schema_path], registry=registry, format_checker=FormatChecker())
        fixture_errors = list(validator.iter_errors(instance))
        expected_invalid = ".invalid-" in fixture.name
        if expected_invalid and not fixture_errors:
            fail(f"invalid fixture unexpectedly accepted: {fixture.name}")
        if not expected_invalid and fixture_errors:
            fail(f"valid fixture rejected: {fixture.name}: {fixture_errors[0].message}")
    ok("JSON Schema fixtures (Draft 2020-12 engine)")
except ImportError:
    ok("JSON Schema structure (optional full engine unavailable)")
except Exception as exc:
    fail(f"JSON Schema validation failed: {exc}")

if not errors:
    ok("topology/catalog consistency")
    ok("security and production invariants")
    print(f"OK: {len(checks)} validation groups; {len(catalog.get('events', []))} events, {len(queue_by_name)} queues.")
    for check in checks:
        print(f"  - {check}")
    raise SystemExit(0)

for error in errors:
    print(f"ERROR: {error}", file=sys.stderr)
print(f"FAIL: {len(errors)} error(s), {len(checks)} successful validation group(s).", file=sys.stderr)
raise SystemExit(1)
