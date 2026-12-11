# Technical architecture

| Module | Responsibility |
|---|---|
| models | Schema validation, bounded JSON serialization |
| store | SQLite repository, workflow snapshots, job claims, schedules |
| engine | Step resolution, registry, retry logic, worker lifecycle |
| api | Authenticated REST and webhook endpoints, request size limits |
| cli | Local operator commands |
| gui | Workflow editing, run inspection and schedule management |
| presentation | Template definitions, field conversion and reorder logic |
| studio_widgets | Reusable canvas, inspector and dashboard |
| paths | Application data path, resource discovery and rotating logging |

## Data model

```mermaid
erDiagram
    WORKFLOWS ||--o{ RUNS : snapshots
    WORKFLOWS ||--o| SCHEDULES : defines
    RUNS ||--o{ EVENTS : records
```

The logical relationship to workflows for runs is by ID; the copied JSON snapshot ensures edits cannot change queued jobs. The SQLite schema has a foreign key for schedules. Runs use an index on status/created; events use an index on run ID/sequence.

State transition: queued → running → succeeded/failed; queued → cancelled; running → interrupted (manual recovery after worker termination). No automatic replay. Store operations use separate short-lived connections and transactions; BEGIN IMMEDIATE serializes queue claims and schedule ticks. WAL permits concurrent reads. There is no distributed transaction across HTTP and SQLite, so do not claim exactly-once execution. A run is processed by one worker at a time; each worker is sequential. Multiple processes can share the same local DB, not a network filesystem.
