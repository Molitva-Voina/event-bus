# Migration from current integrations

The codebase currently has HTTP/HMAC event delivery and existing outbox/inbox
building blocks. Migration is intentionally service-by-service; this repository
does not silently replace those integrations.

1. Deploy this broker and import topology. Connect Monitoring and confirm alerts.
2. Add Community and Prayer consumers first. Each consumer must
   have the inbox transaction and duplicate tests before it receives traffic.
3. Adapt the existing Identity, Content and Community outbox workers to AMQP
   confirms and the canonical envelope. Add Prayer events through its local
   outbox. Never map secret-bearing legacy payload fields into the new schemas.
4. During a time-bounded dual-publish window, attach transport/result metrics and
   compare consumer effects by `eventId`. Record an owner and removal date for
   every old sink.
5. Disable the Community `EVENT_BUS_URL`, Identity event sinks and Prayer HMAC
   path only after consumer parity, backlog zero and a tested rollback.

Sensitive Notifications commands remain authenticated HTTP calls. Notifications
does not consume generic domain facts without an explicit recipient and template.
Identity checks, catalog reads and media-room creation remain synchronous internal APIs.
Content contact-form bodies and email addresses are not events.

Suggested first vertical slice:

- producer: Identity publishes `identity.account.blocked.v1` from its transaction;
- consumers: Community and Prayer mark their local projections through inbox;
- acceptance: restart broker between confirm and consume, submit a duplicate,
  force one temporary failure, then send one schema-invalid message to DLQ.
