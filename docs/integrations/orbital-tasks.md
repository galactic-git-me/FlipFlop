# Orbital Tasks lifecycle integration

FlipFlop API writes paid PC-sale and build-phase events to the PostgreSQL `orbital_task_outbox` table in the same transaction as the source event. The one-minute scheduler delivers up to 20 events per run and retries failures with exponential backoff. Delivery stops after 12 failed attempts and preserves the last error for diagnosis. Event keys are stable and Orbital ingestion is idempotent.

Configure these values in the FlipFlop API process environment:

- `ORBITAL_TASKS_WEBHOOK_URL`: the Orbital `/api/webhooks/flipflop` URL reachable from the FlipFlop API host. For a colocated local development setup, use `http://127.0.0.1:8765/api/webhooks/flipflop`.
- `FLIPFLOP_WEBHOOK_SECRET`: the same secret configured in Orbital's `.env.local`.

Apply the `20261128_orbital_tasks` Alembic migration before starting the updated API. The delivery scheduler runs with the existing FlipFlop scheduler; production activation must follow the normal deployment workflow.

Events are emitted for confirmed ready-to-ship storefront/eBay sales, paid customer PC orders, PC flips sold through the API or detected by the eBay/email monitors, prebuilt order transitions into `BUILDING`, and PC flips entering their `building` stage. Payloads include event/order identity, product type/name, channel when known, and occurrence time. They exclude buyer contact details and sale price.
