# Ridgeline Quote Approvals

## Repository

[t1xg0/ridgeline-quote-approvals](https://github.com/t1xg0/ridgeline-quote-approvals)

## How to Run

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). Run commands from the repository root.

```bash
uv sync --locked
```

Start the supplied stock mock in one terminal. Disabling random failures makes the sample output deterministic:

```bash
MOCK_FAILURE_RATE=0 MOCK_LATENCY_MS=0 uv run python data-pack_platform/mock_stock_api.py
```

Start the service in a second terminal. The explicit clock is required for the supplied samples; omit `CURRENT_TIME` for live operation:

```bash
CURRENT_TIME=2026-10-12T09:30:00-05:00 uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Process all ten samples and write `outputs/routing_results.json`:

```bash
uv run python -m app.cli --as-of 2026-10-12T09:30:00-05:00
```

The CLI calls the same application service as the HTTP API and uses the real HTTP stock integration. It preserves input order and replaces the output file atomically. Repeating an unchanged draft ID returns its persisted result and audits the replay. Reusing that ID with changed data returns a conflict.

Run the tests and static checks:

```bash
uv run pytest -q
uv run ruff check app tests scripts
uv run ruff format --check app tests scripts
```

The tests use temporary databases, a fixed clock, and controlled HTTP responses. They do not depend on a running stock mock or modify the supplied data pack.

Open http://127.0.0.1:8000/docs for interactive API documentation. Every business endpoint accepts an `X-User-ID` header; use specialist `S01`, West manager `U01`, Central backup `U04`, or VP `U05`. The health endpoint is public.

| Endpoint                              | Behavior                                                                                                                |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `GET /health`                       | Application liveness                                                                                                    |
| `POST /drafts/process`              | Specialist-only ingestion; body is `{"drafts": [...]}`; returns routing results                                       |
| `GET /quotes`                       | List summaries; filter by `workflow_status`, `approver_id`; paginate with `limit`, `offset`                     |
| `GET /quotes/{draft_id}`            | Typed original draft, priced lines, stock evidence, policy snapshot, workflow, approval stages, and current version     |
| `POST /quotes/{draft_id}/decisions` | Approve/reject the current stage with `decision`, `expected_version`, optional `comment`, and `confirmed_flags` |
| `GET /quotes/{draft_id}/audit`      | Ordered business audit events                                                                                           |

For example:

```bash
curl -s http://127.0.0.1:8000/drafts/process \
  -H 'Content-Type: application/json' -H 'X-User-ID: S01' \
  --data-binary @data-pack_platform/draft_quotes.json

curl -s http://127.0.0.1:8000/quotes/DQ-24101/decisions \
  -H 'Content-Type: application/json' -H 'X-User-ID: S01' \
  -d '{"decision":"approve","expected_version":1}'
```

Run the repeatable API demo while both servers are running:

```bash
uv run python scripts/demo.py
```

It displays the ten routing results, approves a specialist-only quote, completes the Central backup workflow, resolves a flagged extraction, and prints audit events. Already approved demo cases are skipped.

Settings are read from the process environment. `.env.example` intentionally lists names without values; the service does not automatically load a `.env` file.

| Setting           | Default / purpose                                                    |
| ----------------- | -------------------------------------------------------------------- |
| `DATABASE_URL`  | `sqlite:///./var/quotes.db`; application-owned storage             |
| `REPORTING_DIR` | Supplied `data-pack_platform/reporting_db` directory               |
| `RULES_PATH`    | `config/approval_rules.json`                                       |
| `STOCK_API_URL` | `http://127.0.0.1:8080`                                            |
| `CURRENT_TIME`  | Actual UTC time when absent; timezone-aware override for demos/tests |

Use `DATABASE_URL=sqlite:///./var/fresh-demo.db` on both service and CLI commands for an isolated fresh demonstration. The application creates missing tables; existing data is preserved.

## Approach

The business goal is to reduce approval waiting time by making quotes reviewable and assigning the correct available approver immediately. **The most important decision is to automate preparation and routing while preserving explicit human approval.**

The application uses FastAPI, Pydantic, synchronous SQLAlchemy, SQLite, and HTTPX. Layers are separated under `app/`:

- `api/`: HTTP routing, identity dependencies, response contracts.
- `schemas/`: validated drafts, nested quote lines, stock evidence, decisions, and outputs.
- `services/`: pricing, routing, processing, and approval rules; application transactions.
- `repositories/`: SQLAlchemy persistence operations; repositories never commit independently.
- `integrations/`: read-only CSV reporting adapter and HTTP stock client.
- `database/`: engine, session setup, and exactly three business tables.
- `core/`: settings, validated policy configuration, business clock, and errors.

`quote_processed` stores original drafts and Pydantic-validated lines/evidence as JSON, alongside searchable routing and workflow columns. `approvals` stores each requested stage and decision. `audit_transactions` stores append-only business events. Money is calculated using `Decimal` and persisted as integer cents; decimal values inside JSON snapshots are strings. The required routing output serializes amounts and percentages as JSON numbers.

Pricing selects contracts valid on the Central business date, including both validity boundaries; otherwise it uses list price. An expired contract produces a line flag. Proposed discount applies to the selected price. Each line total rounds half-up to cents, and net total is their sum. Effective discount is `100 * (1 - net_total / list_total)`; its full precision determines routing, then its displayed value rounds to two decimals. The routing priorities are VP above 25%; otherwise regional manager above 15% or at least $25,000; otherwise specialist only.

Rules live in `config/approval_rules.json`. They are validated and reread for each processing request, and snapshotted on the quote. Regional/VP assignments are configurable; approver roles, availability dates, and backups come from reporting CSVs. Absence dates are inclusive. Backup chains are followed with cycle/missing-backup detection. An unresolved route returns a visible 503 and commits no partial batch.

The policy mentions specialist review before authorization and specialist final approval. We implement the conservative interpretation:

```text
Specialist-only: specialist review/approval -> approved
Manager/VP: specialist review -> routed authorization -> specialist final sign-off -> approved
Any pending stage: reject -> rejected
Duplicate: linked to original, no approval request
```

Low-confidence, expired-price, and stock-related flags require the specialist to set `confirmed_flags=true` and provide a resolution comment before approving. Original flags and evidence are retained. Routing status (`specialist_only`, `approver_required`, `duplicate`) is separate from lifecycle state. No endpoint sends quotes to customers or writes to SAP.

The checked-in sample output contains three specialist-only quotes, six requiring additional approval, and one duplicate. Important examples:

- `DQ-24103`: proposed 22% becomes effective 26.22% after contract pricing; VP `U05` is required.
- `DQ-24106`: $47,652 net requires a manager even with a 5% discount; Central manager `U02` is out, so `U04` is assigned.
- `DQ-24107`: expired contract falls back to list pricing with a flag; another valid contract makes the quote's effective discount 15.38%, requiring `U01`.
- `DQ-24110`: duplicate of `DQ-24102`, with no second approval request and `approver_id=null`.

Stubs and scope decisions to explain on the recording:

- The provided stock server and reporting export represent Ridgeline's real read-only systems. Production adapters would use the internal API and reporting database with read-only credentials.
- Identity uses the permitted `X-User-ID` demonstration mechanism. It is not authentication suitable for production.
- Editing is deferred. A production edit creates a new content version, validates and reprices the entire quote, rechecks stock, reroutes, invalidates old approvals, and records field-level before/after values. No price-edit endpoint is exposed.
- Quote delivery is outside this service's demo scope. A production delivery process must require the fully approved quote version.

## Reliability

- **Stock failures:** bounded configurable attempts, HTTP timeouts, exponential backoff, and capped `retry_after_seconds` handling for transient HTTP failures and transport errors. Invalid/incomplete stock payloads are retried. Exhaustion yields `unavailable` evidence plus a quote-wide review flag; prices and routing are still produced. API batch calls contain at most 50 unique parts. Non-transient HTTP errors become unavailable without repeated calls.
- **Freshness:** stock older than 24 hours and reporting exports older than 36 hours are flagged; exact boundaries are allowed. The sample export is 31.5 hours old and fresh. `RL107944` stock is 49.5 hours old and stale. Future-dated stock/reporting timestamps also require confirmation. Missing reporting data fails visibly with 503; unknown customers/products, units, or ambiguous contracts return 422 without inventing prices.
- **Stock interpretation:** zero across all warehouses and missing parts need specialist attention. Positive but insufficient quantity is not an additional routing rule in the supplied policy. Warehouse allocation and stock reservation are deferred; availability is not a reservation.
- **Duplicates:** same RFQ and canonicalized identical line fields inside an inclusive 24-hour window; array ordering does not matter. The upstream `created_at` is treated as its received timestamp for this sample adapter, and the lookup uses the processing clock's lookback window. Production should record trusted ingestion time. Changed RFQ or line fields create a new request. Discount and note are outside the specified duplicate key. Duplicates retain their own calculated financial values/evidence, link directly to the original, and have no pending stages. A customer mismatch on an otherwise matching RFQ/lines is a conflict.
- **Consistency:** each batch writes atomically; upstream calls happen before the write transaction. Approval state, decision, and audit event share a transaction. ORM optimistic version checks and client `expected_version` reject stale decisions. SQLite foreign keys and approval-stage uniqueness are enabled. Concurrent processing collisions return 409 for safe retry. These checks do not replace a production queue/idempotency design.
- **Access:** known specialists ingest and sign off; only the resolved primary/backup authorizes the routed stage. Out-of-office actors cannot approve. All known users may read quotes and audit history in this demo. A rejection requires a comment. There is no public mutation route for flags, prices, or audit events.
- **Audit:** records ingestion, duplicate detection, replay, and each decision, including actor, timestamp, state/version transitions, comments, and flag acknowledgments. Ingestion events include routing and stock retry-attempt counts; the quote preserves policy and pricing/stock evidence. Quote reads and health checks are not business mutations. Append-only is enforced by application API/repository design; database administrators can still alter the demo file.
- **Clock:** sample business decisions use the fixed clock; omit the override in production. Approver availability is resolved when processing the quote. Production needs a job to reroute pending requests when availability changes.
- **Tests:** approval tiers and threshold precedence, contract/confidence/freshness boundaries, backup dates/chains/cycles, retries and timeouts, duplicate identity/window, all ten expected outputs, authorization, rejection, version conflicts, and rollback when audit persistence fails.

## Production

The following is the proposed AWS production architecture. It is a design for the next deployment phase; AWS resources, Cognito authentication, PostgreSQL migrations, and asynchronous workers have not been provisioned or implemented by this repository. The running challenge application still uses SQLite, `X-User-ID`, local rules, and synchronous processing.

ECS Fargate, Cognito, an Application Load Balancer, CloudWatch, a VPC, and Secrets Manager form the deployment foundation. Add shared RDS PostgreSQL storage before running multiple API tasks. Add SQS and a separate worker service when implementing durable asynchronous intake/recovery. About 400 RFQs per week calls for a modest deployment focused on availability and approval waiting time, with capacity increased from measured demand.

```mermaid
flowchart TB
    People[Specialists / Managers / VP]
    Extraction[RFQ extraction service]
    Cognito[Amazon Cognito - user and service identities]
    Images[Amazon ECR - versioned images]
    Secrets[AWS Secrets Manager]
    Rules[AWS AppConfig - versioned rules]
    Logs[CloudWatch Logs / Metrics / Alarms]
    Queue[Amazon SQS - quote processing]
    DLQ[SQS dead-letter queue]

    subgraph VPC[Application VPC - two Availability Zones]
        ALB[Internal Application Load Balancer - HTTPS]
        subgraph Compute[Private application subnets]
            API[ECS Fargate API service - two or more tasks across AZs]
            Worker[ECS Fargate worker service - processing and dispatch loops]
        end
        subgraph Data[Isolated database subnets]
            DB[(RDS PostgreSQL Multi-AZ - application data)]
        end
        Endpoints[VPC endpoints for supported AWS services]
        Hybrid[Site-to-Site VPN or Direct Connect]
    end

    subgraph Ridgeline[Ridgeline on-premises systems]
        SAP[Existing SAP system]
        Reporting[(Read-only reporting database)]
        Stock[Read-only hourly stock API]
        SAP -->|Existing nightly export| Reporting
    end

    People -->|Sign in| Cognito
    Extraction -->|Service access token| Cognito
    People -->|HTTPS and access token via corporate connectivity| ALB
    Extraction -->|HTTPS and ingestion scope via corporate connectivity| ALB
    ALB -->|IP targets and health checks| API
    API -->|Cached JWKS refresh| Cognito
    API -->|Intake / approvals / audit transactions| DB
    Worker -->|Canonical quote state and processing leases| DB
    Worker -->|Publish persisted pending work| Queue
    Queue -->|Receive jobs and acknowledge after commit| Worker
    Queue -->|Repeated delivery failure| DLQ
    API -->|Read current approver directory| Hybrid
    Worker -->|Pricing and stock reads| Hybrid
    Hybrid -->|SELECT only| Reporting
    Hybrid -->|GET only| Stock
    API -.-> Endpoints
    Worker -.-> Endpoints
    Endpoints -.-> Secrets
    Endpoints -.-> Rules
    Endpoints -.-> Logs
    Endpoints -.-> Queue
    Endpoints -.-> Images
```

The VPC boundary contains our load balancer, task network interfaces, and database. Cognito, SQS, CloudWatch, ECR, AppConfig, and Secrets Manager are regional managed services; they are accessed from the VPC. Interface endpoints provide private access where supported. Use ECR API/Docker endpoints plus the S3 gateway endpoint for image layers, and controlled HTTPS egress for required public identity/JWKS endpoints. Cache signing keys and refresh on rotation. The endpoint node groups these paths for readability; identity traffic has its separately controlled HTTPS route. [Fargate networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-networking.html), [ECR private endpoints](https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html).

| Component                   | Production responsibility                                                                       |
| --------------------------- | ----------------------------------------------------------------------------------------------- |
| Application Load Balancer   | HTTPS termination using an ACM certificate, request distribution, and target health checks      |
| ECS Fargate API service     | Stateless quote reads, durable intake, and transactional human decisions                        |
| ECS Fargate worker service  | Pricing/stock processing, persisted-work dispatch, bounded retries, and recovery                |
| RDS PostgreSQL Multi-AZ     | Shared quote, approval, audit, and processing state across all task replicas                    |
| Cognito                     | Verified user identities, company SSO federation where available, and scoped service identities |
| CloudWatch                  | Structured operational logs, metrics, dashboards, and actionable alarms                         |
| Secrets Manager             | Database and upstream credentials with scoped IAM access and rotation                           |
| AppConfig                   | Validated, versioned approval rules with controlled rollout                                     |
| SQS and dead-letter queue   | Decouple processing from HTTP requests and expose repeatedly failing work                       |
| ECR and deployment pipeline | Build once, test/scan, and deploy immutable container image digests                             |

**Networking and availability.** Default to an internal ALB because this workflow serves employees and an internal extraction integration. Provide corporate VPN/private connectivity for its callers. If remote access without corporate connectivity becomes a requirement, use an internet-facing ALB in public subnets with HTTPS and WAF; keep application tasks and RDS private in either case. The API service runs at least two tasks distributed across two AZs, with no public task IPs. Use ALB target type `ip`, matching Fargate's task network interfaces. ALB health checks use `/health`; a stock outage must not mark every API container unhealthy. ECS replaces failed tasks. Test database readiness and migrations during deployment rather than treating an upstream stock failure as a container failure. [ECS ALB integration](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/alb.html).

Security groups allow caller traffic only to the ALB HTTPS listener, ALB-to-API traffic only on the container port, and API/worker-to-RDS traffic only on PostgreSQL's port. Database subnets have no direct internet route. Restrict task egress, endpoint policies, IAM permissions, and on-premises firewall routes to the required services. The reporting integration uses a SELECT-only account, and stock uses GET-only access over private hybrid connectivity; the application has no SAP write credentials or SAP write integration. A VPC is one layer of these controls, not a replacement for identity and authorization.

**Authentication and authorization.** Clients send a Cognito access token as `Authorization: Bearer ...`. FastAPI validates its signature using cached trusted JWKS, its issuer, expiration, `token_use=access`, allowed client ID, and required API scopes (and a configured resource audience when applicable). A trusted mapping converts the verified Cognito subject into the Ridgeline approver ID. Specialist/approver groups provide coarse role checks; the service still checks the exact assigned approver or authorized backup for that quote stage. Production rejects the demo `X-User-ID` mechanism. An extraction-service client receives an ingestion-only scope and cannot make human approval decisions. This design performs bearer-token verification in FastAPI; ALB's separate browser-login authentication flow is not assumed. [Cognito token validation](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-tokens-verifying-a-jwt.html), [access-token claims and scopes](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-access-token.html).

**Shared database and the three-table design.** Keep `quote_processed`, `approvals`, and `audit_transactions`; migrate the nested snapshots to PostgreSQL JSONB where useful, retain integer-cent money and optimistic version checks, and keep the quote/decision/audit transaction boundary. All API and worker replicas use the same application database. Use a PostgreSQL driver, Alembic migrations run once per release, encrypted connections/storage, bounded connection pools, backups with point-in-time recovery, and tested restoration/failover. Replace startup `create_all()` with migration management. RDS Multi-AZ provides a standby for availability; that standby does not serve read traffic. Add a read replica only if measured read demand justifies one. [RDS Multi-AZ behavior](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html).

**Durable intake, duplicate detection, and recovery.** This is a planned change from the current synchronous processor:

1. Authenticate the caller and perform structural validation. A production asynchronous intake endpoint persists the original draft, a trusted receipt timestamp, and pending processing state before pricing or stock access. Return `202 Accepted` only after that transaction commits, with the canonical quote ID and a status URL. The current `POST /drafts/process` contract remains the challenge/demo synchronous contract until an explicit API change is introduced.
2. Check the same-ID idempotency record before contacting upstream services. Serialize concurrent canonical matching for the same RFQ and normalized line fingerprint in PostgreSQL (for example, with a transaction-scoped advisory lock), then apply the existing 24-hour business rule. The lock key follows the RFQ/line match, and a customer mismatch remains a conflict. An identical same-ID replay returns the existing record; a different duplicate draft links to it and creates no new approval stages. Idempotency includes a payload-hash conflict check.
3. Keep durable dispatch/recovery fields in `quote_processed`: a separate `processing_status`, `attempt_count`, `last_error`, `next_attempt_at`, `lease_until`, and processing/content version. Allow the pre-processing record to exist before totals are known. A dispatcher in the worker service scans persisted eligible work and publishes canonical quote IDs to SQS. Sending and recording dispatch are deliberately retryable: a crash between them may publish twice, but must not lose the persisted work. A reconciler reschedules expired leases within the retry budget and exposes exhausted work for intervention. This preserves three domain tables without making the immutable audit log a mutable queue. The database/SQS dual-write failure is the same problem addressed by the [transactional outbox pattern](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html).
4. A worker claims the canonical record with an atomic state/version/lease check, then applies pricing, stock retries, freshness flags, and routing using the shared service layer. It commits processing results, the initial specialist stage, and the audit event before acknowledging the SQS message. Completed jobs and overlapping duplicate deliveries are handled idempotently. Set/extend message visibility for processing duration and use a retry budget plus a dead-letter queue with alarms and an audited redrive procedure. SQS standard queues can redeliver messages, so the queue cannot replace application idempotency. [SQS delivery semantics](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues-at-least-once-delivery.html), [visibility timeout](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html).
5. Stock retry exhaustion is a successfully processed quote with an unavailable-stock review flag, as required by the challenge. Transient reporting/database failures use the processing recovery path. After processing reaches specialist review, acknowledge the processing message; the hours-long human approval workflow remains in PostgreSQL. A duplicate never restarts or bypasses already recorded human decisions. Human approve/reject requests stay synchronous, authorized, version-checked, and audited.

**Secrets and service permissions.** Store application database/reporting credentials and upstream API credentials in Secrets Manager. Give the ECS execution role only the image/logging/secret-injection permissions needed at task startup; give API and worker task roles only their own runtime AWS permissions. Use role-provided temporary AWS credentials instead of static AWS access keys. Keep normal settings and business rules in configuration. When secrets are injected as environment variables, rotation requires a coordinated new task deployment; existing containers do not automatically receive rotated values. Runtime retrieval requires a refresh/cache strategy. Never log secret values, bearer tokens, or full request bodies. [ECS secret injection and rotation](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/secrets-envvar-secrets-manager.html), [task IAM roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html).

**Logging, metrics, and business audit.** Emit structured JSON to stdout/stderr and configure ECS `awslogs` to send it to CloudWatch Logs. Include correlation ID, quote ID, route, latency, outcome, and sanitized error information; use restricted log access and explicit retention. Instrument metrics deliberately: sending logs alone does not create every required application metric. Keep the authoritative business approval history in `audit_transactions`; CloudWatch serves operational diagnosis. [ECS CloudWatch logging](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/using_awslogs.html).

Monitor API latency and 5xx rate; healthy targets, task restarts, CPU and memory; database connections and failures; stock retries, unavailable/stale data, worker retry counts, SQS oldest-message age and dead-letter depth. Track draft-to-final-approval p50/p95 and split specialist queue time from manager/VP waiting time. Alert on aging approvals and audit-write failures. An EventBridge-scheduled task can scan pending approvals, send reminders through an approved notification channel, and reroute newly unavailable approvers under the configured policy, recording every reassignment. Keep individual quote IDs in logs rather than unbounded metric dimensions. Use real operational timestamps in production and remove `CURRENT_TIME`.

**Scaling.** Scale the API service independently using CPU/memory and ALB request load, with a two-task availability floor, maximum capacity, and cooldowns. Scale workers by SQS backlog per task, and alert on oldest-message age. Bound worker concurrency to the hourly stock API's capacity and database connection budget. Use per-task connection-pool limits so adding tasks does not exhaust PostgreSQL. Start with a small worker fleet; enable additional replicas as processing backlog requires. Measure before adding database read replicas, caching, or more services. [ECS Service Auto Scaling](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-auto-scaling.html).

**Rules without releases.** Move the validated JSON rules to AppConfig with an approved/versioned rollout and rollback process. API/worker tasks cache a last-known-good validated configuration for a bounded period and reject processing if no acceptable policy is available. Record the applied policy version and content on each quote; a new policy does not silently invalidate or grant existing approvals. Re-evaluation creates an explicitly audited quote content version and new required approval stages. Availability/delegation information still comes from the authoritative approver directory. [AppConfig](https://docs.aws.amazon.com/appconfig/latest/userguide/what-is-appconfig.html).

**Deployment and the next two weeks.** Define the VPC, ECS services, ALB, RDS, IAM, endpoints, alarms, and configuration using infrastructure as code. Build/test/scan a non-root container, push a versioned image to ECR, run reviewed migrations, then roll out API/worker services with health checks and rollback. Prefer short-lived deployment credentials, and separate deployment/migration/database roles. Stage the work as follows:

- First: PostgreSQL migrations and real database integration tests, Cognito JWT verification and assignment checks, container build, and a two-AZ Fargate/ALB deployment.
- Next: durable intake, concurrency-safe duplicate matching, dispatch/recovery fields, SQS workers/dead-letter handling, and crash/replay tests.
- Then: AppConfig, Secrets Manager rotation drills, CloudWatch dashboards/alarms, approval reminders/rerouting, and a recovery runbook. Test instance/AZ failure, expired tokens, unauthorized assignees, unavailable upstreams, failed secret refresh, database restoration, and process termination before/after commit.
- Follow with audited editing/repricing and a customer delivery integration that accepts only the fully approved quote content version. Give the audit database role insert/read permissions without update/delete where practical, plus a protected retention/archive policy.

For the recording, explain the plan before coding, demonstrate the sample routes and human decisions, show the production diagram, and identify every stub. The requested segments total 56 minutes plus approximately 3 minutes for submission. Before submitting, add the public repository URL, commit/push, and create `ridgeline-quote-approvals.zip` containing source, tests, output, `.chat-history/`, and `.env.example`. Exclude `.env`, `.venv/`, local databases, caches, and `.git/`. Submit the ZIP and the public Google Drive link to the MP4.
