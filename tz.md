# Техническое задание: Event Bus на RabbitMQ

Дата: 2026-09-07  
Статус: к реализации  
Тип проекта: отдельный инфраструктурный проект

## 1. Архитектурное решение

В качестве Event Bus использовать RabbitMQ.

RabbitMQ — это отдельный инфраструктурный сервис/контейнер, аналогично PostgreSQL или MinIO, а не еще один прикладной микросервис. Собственный HTTP API для «Event Bus» создавать не требуется. Доменные сервисы подключаются к брокеру по AMQP 0-9-1 через клиентские библиотеки.

Назначение шины — асинхронная передача уже произошедших доменных фактов между сервисами. Синхронные запросы данных и команды, от которых нужен немедленный ответ, остаются HTTP-вызовами.

## 2. Границы применения

Через RabbitMQ передавать:

- события жизненного цикла учетной записи;
- события публикации и изменения контента;
- безопасные события Community;
- события расписания и состояния молитвенных сессий;
- технические события, не содержащие секретов или приватного содержимого.

Через RabbitMQ не передавать:

- access/refresh token;
- токены сброса пароля и подтверждения email;
- SMTP credentials;
- presigned URL с чувствительными параметрами;
- приватные сообщения и полный текст закрытых публикаций;
- пароли, секретные ключи и service JWT;
- команды, требующие немедленного синхронного результата.

Адресные команды на отправку email идут по защищенному HTTP в Notifications. Проверка личности, получение каталога и создание медиакомнаты остаются синхронными внутренними API.

## 3. Развертывание

Создать отдельный каталог `event-bus` со следующими инфраструктурными артефактами:

- Docker Compose для локальной среды;
- production-пример конфигурации без секретов;
- декларативные definitions/policies;
- healthcheck;
- runbook резервного копирования, восстановления и обработки DLQ;
- README с подключением сервисов.

Требования:

- использовать официальный RabbitMQ management image;
- выбрать, проверить и зафиксировать точную версию, не использовать `latest`;
- хранить данные в отдельном persistent volume;
- создать vhost `/molitva`;
- Management UI публиковать только на localhost в dev, в production — только во внутренней административной сети;
- AMQP-порт не публиковать в Интернет;
- в production использовать TLS и secrets вместо значений в репозитории;
- задать resource limits, disk free limit и memory watermark;
- настроить корректный graceful restart.

## 4. Учетные записи и права

Создать отдельного пользователя для каждого сервиса:

- `identity`;
- `content`;
- `community`;
- `prayer`;
- `notifications`;
- `monitoring` — только необходимые read/metrics-права.

Каждая учетная запись получает минимальные configure/write/read permissions. Один общий логин для всех сервисов запрещен. Пароли и сертификаты не коммитятся.

## 5. Топология

### 5.1. Exchanges

- durable topic exchange `molitva.events`;
- durable dead-letter exchange `molitva.dlx`.

При необходимости retry реализовать TTL-очередями и dead-letter routing, без обязательной зависимости от стороннего delayed-message plugin.

### 5.2. Очереди

Очередь принадлежит потребителю, а не издателю. Начальный набор:

- `notifications.events`;
- `community.identity-events`;
- `prayer.identity-events`;
- дополнительные очереди создаются только под фактического consumer.

Основные очереди должны быть durable quorum queues. Для каждой очереди предусмотреть:

- собственный routing binding;
- retry queue или уровни retry с TTL;
- конечную DLQ;
- лимит длины/размера и политику переполнения, исключающую молчаливую потерю;
- настраиваемый delivery limit.

Не создавать одну общую очередь для всех сервисов: конкурирующие consumers тогда будут забирать события друг у друга.

## 6. Routing keys и каталог событий

Routing key равен типу события в lower-case dot notation, например:

- `identity.account.created.v1`;
- `identity.account.email-verified.v1`;
- `identity.account.blocked.v1`;
- `identity.account.deleted.v1`;
- `content.item.published.v1`;
- `content.item.updated.v1`;
- `community.group.created.v1`;
- `community.post.published.v1`;
- `prayer.session.scheduled.v1`;
- `prayer.session.started.v1`;
- `prayer.session.cancelled.v1`;
- `prayer.session.ended.v1`.

Создать версионируемый каталог событий со схемой payload, владельцем, consumers и правилами совместимости. Новая несовместимая структура получает новую версию события.

## 7. Канонический envelope

```json
{
  "eventId": "uuid",
  "eventType": "identity.account.created",
  "eventVersion": 1,
  "occurredAt": "2026-09-07T12:00:00.000Z",
  "producer": "identity",
  "correlationId": "uuid-or-trace-id",
  "causationId": "uuid-or-null",
  "payload": {}
}
```

Требования:

- `eventId` глобально уникален;
- время в UTC ISO 8601;
- `producer` должен соответствовать credential издателя;
- content type `application/json`;
- сообщения persistent;
- schema validation до публикации и после получения;
- ограничение максимального размера сообщения;
- большие файлы не передаются — только стабильные идентификаторы объектов.

## 8. Гарантии доставки

Принять модель `at-least-once`.

Издатель обязан:

- фиксировать событие в transactional outbox в одной транзакции с доменным изменением;
- публиковать persistent message;
- использовать publisher confirms;
- помечать outbox отправленным только после broker confirm;
- повторять публикацию после временных ошибок;
- восстанавливать зависшие outbox-записи после рестарта.

Потребитель обязан:

- использовать manual ACK;
- подтверждать сообщение только после успешной локальной транзакции;
- иметь inbox/deduplication по `eventId`;
- быть идемпотентным;
- временную ошибку направлять на retry;
- невалидное или исчерпавшее попытки сообщение направлять в DLQ;
- не делать бесконечный immediate requeue.

Ровно-однократная доставка RabbitMQ не предполагается. Бизнес-эффект ровно один раз достигается идемпотентностью consumer.

## 9. Клиентский стандарт для сервисов

Каждый сервисный проект реализует собственный адаптер RabbitMQ, но соблюдает единый контракт:

- конфигурация `RABBITMQ_URL` либо раздельные host/port/vhost/user/secret;
- connection recovery с backoff и jitter;
- один долгоживущий connection и управляемое число channels;
- publisher confirms;
- consumer prefetch из конфигурации;
- graceful shutdown;
- JSON schema validation;
- correlation/trace propagation;
- метрики publisher, consumer, retry и DLQ;
- запрет логирования полного payload по умолчанию.

Не размещать общий runtime package так, чтобы его обновление блокировало независимые релизы. Общими должны быть спецификации и тестовые fixtures; библиотека допустима только при осознанном versioning.

## 10. Миграция текущих интеграций

Переход выполнять поэтапно:

1. Развернуть RabbitMQ и создать topology.
2. Реализовать consumers с inbox и безопасной обработкой дублей.
3. Добавить издателям transactional outbox и публикацию с confirm.
4. На переходном периоде разрешить dual-publish только с наблюдаемостью и фиксированным сроком отключения старого транспорта.
5. Сравнить результаты старого и нового каналов.
6. Отключить старые HTTP/HMAC event sinks только после подтвержденного consumer parity.

Особое внимание:

- Identity: существующие event sinks перевести на RabbitMQ, не публикуя секретные данные;
- Community: заменить HTTP `EVENT_BUS_URL` на AMQP producer/consumer;
- Prayer: заменить событийную HMAC-интеграцию с Identity только после готовности inbox consumer;
- Content: публиковать только безопасные факты, не тело контактной формы и не email;
- Notifications: может потреблять безопасные события, но чувствительные доставки продолжает принимать по HTTP.

## 11. Наблюдаемость

Включить поддерживаемые RabbitMQ Prometheus metrics и передать их Monitoring.

Обязательные показатели:

- состояние node и cluster;
- connections/channels/consumers;
- ready/unacked messages по очередям;
- publish/deliver/ack rates;
- redeliveries;
- publisher confirms и failures;
- размер и возраст сообщений retry/DLQ;
- memory, disk, file descriptors;
- alarms и blocked connections.

Alert минимум на:

- недоступность брокера;
- отсутствие consumer у рабочей очереди;
- рост DLQ;
- превышение возраста старейшего сообщения;
- disk/memory alarm;
- длительно blocked connection.

## 12. Безопасность

- TLS между сервисами и брокером в production.
- Отдельные credentials и минимальные permissions.
- Management UI только во внутреннем контуре.
- Отключить guest remote access.
- Секреты не хранить в Compose, definitions или Git.
- Ограничить максимальный размер сообщения.
- Добавить allowlist event types для каждого publisher и consumer.
- Документировать процедуру ротации пароля/сертификата без полной остановки системы.

## 13. Backup и эксплуатация

Документировать:

- что резервируется: definitions, policies, users без открытых secrets, persistent data согласно выбранной стратегии;
- восстановление topology в чистом окружении;
- безопасный replay DLQ;
- purge только по отдельному подтвержденному runbook;
- обновление RabbitMQ по поддерживаемому upgrade path;
- действия при disk alarm, split brain и поврежденном сообщении.

## 14. Проверки и критерии приемки

- Все declarations идемпотентно создаются на чистом брокере.
- Каждый сервис подключается только своими credentials.
- Сообщение сохраняется после рестарта брокера.
- Publisher не удаляет outbox до confirm.
- Дубликат одного `eventId` не повторяет бизнес-эффект consumer.
- Временная ошибка проходит retry с задержкой.
- Poison message попадает в DLQ и не образует бесконечный цикл.
- Остановка consumer приводит к росту очереди и alert.
- Недопустимый event type или schema отклоняются контролируемо.
- В событиях и логах отсутствуют токены, credentials, приватные тексты и presigned URL.
- Monitoring получает метрики брокера.
- Выполнен тест восстановления definitions и документирован replay DLQ.

## 15. Результат проекта

Проект считается готовым, когда RabbitMQ развертывается декларативно, topology и права воспроизводимы, опубликован общий каталог событий, Monitoring видит брокер, а минимум один producer и один consumer успешно проходят интеграционный сценарий с рестартом, дублем и DLQ.

