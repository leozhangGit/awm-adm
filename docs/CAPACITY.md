# Model capacity and storage

Capacity policy separates accumulated knowledge, retained disk use and bounded work. It does not change finite typing, conflict precedence, source meaning, independent requirements or proof assurance.

Capacity is installation-wide policy applied independently to each model. A task captures `adm-capacity-policy/1` with a digest. An identical retry recovers the original task and policy; changing Settings does not reinterpret it. A lower growth limit preserves existing knowledge and permits unchanged or reduced active sets. Net growth must fit the configured limit. Replaced historical identities remain charged to retained storage, not counted twice in the active registry. Predicate capacity remains available through `catalog_predicate_limit`; that existing wire field controls the matching predicate value inside the capacity policy, including for clients that round-trip settings before changing it.

Settings are persisted with compare-and-swap revision checks. New capacity fields are additive; clients that submit the earlier settings shape retain current capacity values. The verified large-model profile supports the accumulated limits below. Configuration above an architectural ceiling is rejected; a valid setting still does not promise that arbitrary finite reasoning will fit an operation’s work/time budget. Existing leaf syntax, finite carrier, query/proof, provider and per-request limits remain separate.

Storage reservations are durable records with work identity, purpose, captured policy, byte count and status. Replays do not allocate twice. A changed request under an existing identity is rejected. Reservations account for actual database/WAL/staging files, concurrent held space and current filesystem free space. Reservations do not expire or prune history automatically. A full store refuses growth while retaining accepted data and uncertain provider accounting.

Capacity diagnostics identify the resource, scope, units, required/current/available values, policy identity and limiting layer. Dispatch state is `null` when the capacity layer has no dispatch evidence; provider-reservation diagnostics can explicitly establish that a call was not sent. Publication state describes this failed change, not all earlier objectives of a task. Diagnostics contain no source contents or provider exception text.

The construction validator retains its 256 KiB private-draft bound. New episode policies default to that value; larger legacy configuration remains readable but resolves new work to the actual bound. Captured historical episode limits are not rewritten. Extraction similarly captures at most the response schema's 100 claims, even if a legacy configuration specified a larger number.

## Immutable artifacts and revisions

Owned schema 20 keeps exact artifacts once per model by SHA-256 digest. Revisions reference an immutable manifest and the original service snapshot envelope through `adm-artifact-revision/1`. Unchanged evidence and declarations are shared across retained revisions. This is physical deduplication: identities, receiver order, source support and old results remain intact. Models never share ownership of an artifact database.

Migration stages exact artifacts and verifies that resolving each reference reproduces the original canonical stored snapshot bytes. Checkpoints retain the original digest. Original revision payloads remain authoritative until verified references replace them transactionally. Interrupted copying resumes without creating a model revision or dispatching providers. Damaged original or staged bytes stop conversion; they are never treated as missing knowledge. The derived manifest inventory can be reconstructed from authoritative manifest bytes.

Small compatible snapshot reads still produce the existing portable representation. A stored reference is internal: it cannot be submitted as a portable snapshot or used to choose a filesystem path. Every artifact read checks its exact digest. Imported proof reports do not become trusted validation.

Artifact reads use a pinned read-only database snapshot without holding the service-wide write lock during streaming. Downloads recheck model deletion between chunks. Failed metadata or artifact staging releases its owned locks and storage reservations, including failures before a staging database can open; accepted generations and revisions remain unchanged.

Use a paired backup before upgrading an installation. Older binaries refuse the newer schema; returning to an older binary requires its matching backup and must not discard newer writes. See [operations](OPERATIONS.md) for backup and recovery.

## Capacity layers

Accumulated counts describe one active model, independently of the number of small operations used to build it. Facts count within the total declaration limit. Entities, predicates and normalized temporal scopes form sparse registries; their Cartesian product is not a set of asserted facts. Each outer language map and the source-identity registry has its own count. Historical versions are charged to retained disk, not counted again as active entries.

Defaults and structural ceilings are 65,536 entries per accumulated registry, 65,536 active declarations, 524,288 reachable artifacts, a 2 GiB canonical snapshot payload and a 2.25 GiB uncompressed archive. Default retained-storage allowances are 16 GiB per model and 64 GiB per installation. `GET /api/v1/settings` reports configured values and supported ranges. Customized startup limits and saved settings remain effective. Both counts and bytes must fit, as must available filesystem space and the operation's local work envelope.

Individual authored interfaces, syntax trees, source items and provider responses remain bounded. One acquisition has at most 32 authored definitions; one Teach plan has at most four children; one extraction has at most 100 claims. Preserved accepted dependencies are receiver-owned references and do not consume the authored-interface allowance. Their full closure is rechecked before publication. Source projection, acquisition and reaffirmation use the same preservation rule. A partial or exhausted validation never publishes a repaired subset.

## Bounded access and provider context

Immutable indexes provide symbol/digest lookup, dependencies, reverse dependencies and revision-bound enumeration. Pages contain at most 100 items and 512 KiB. A cursor binds the model, collection and pinned revision or registry generation; a changed binding returns an explicit stale-cursor result. Missing or damaged indexes require checked reconstruction and never represent empty knowledge. Oversized individual records expose a detail reference; artifact bytes use bounded reads.

Legacy whole-model responses remain available for small models. The `/adms/{id}/model` response refuses an artifact inventory above 2 MiB with `representation_required`, directing clients to pages or snapshot transfers. This is an inline-response boundary, not the model storage limit. The console uses compact model metadata and paged knowledge directly, with independent History, Settings and capacity reads; opening a model never requires the legacy whole-model response. Provider selection is separate: at most 256 selected catalog headers fit within 256 KiB, with selected IDs, a digest, filters and explicit coverage. Selection is a retrieval hint. Full local admission and consistency checking never treat a selected context as the complete model.

Model utilization reports pinned indexed counts, snapshot payload bytes, allocated database/WAL/staging bytes and outstanding reservations. It labels the measured revision, registry generations and time. A read does not allocate provider work.

## Local maintenance

A maintenance operation shares 100,000,000 work units and 900 seconds across its validation, indexing and staging phases. The durable journal binds input, model context and captured policy. A restart charges an abandoned lease conservatively; it cannot refill the budget or turn an uncertain provider call into a retry. Cancellation and deletion fence final activation independently of an output already computed.

This envelope is separate from ordinary query/proof limits and from the shared provider-call policy. Provider aggregation retains its queue and execution allowances; newly created orchestration that requires local maintenance adds one shared local envelope, not another allowance for every child. Explicit smaller task bounds remain effective. Exhaustion is inconclusive, never a contradiction or a weaker validation result.

## Snapshot transfers and private compute

`adm-snapshot-stream/1` is a canonical, uncompressed, digest-ordered container. It bounds frame count, payload bytes, archive bytes and role-specific structural/leaf sizes independently. Import verifies ordering, digests, exact required closure, finite definitions, evidence and independent requirements before creating an active independent model. Internal storage references and paths are not public snapshot inputs.

The public transfer protocol creates an import/export identity, accepts at most 1 MiB per upload chunk, retains progress and exposes status. Identical chunks are idempotent; changed bytes at an acknowledged offset are rejected. An optional expected archive digest is compared with the computed full digest; omission never skips artifact or semantic validation. Completing an upload queues local checking. It does not imply acceptance. Browser imports, exports and clones use this protocol without allocating the full archive in browser memory. Operations lists retained transfers and lets the user cancel work or release staged files. Releasing a completed import's files does not delete its model.

Compute processes use receiver-owned read-only handles to pinned revisions or uploaded archives. They cannot choose arbitrary paths, read credentials, open network connections or activate a revision. Large output is written to reserved private staging outside the small container temporary filesystem. The parent verifies output, stages immutable artifacts and indexes in bounded transactions, then performs a short fenced activation. Original artifacts remain authoritative until this commit.

## History and physical storage

Active queue occupancy counts pending work; completed records do not use active slots. Retained source originals, interaction identities, connection versions and dispatch history have separate disk accounting rather than small lifetime-count ceilings. Per-item and pending-intake limits remain effective. No history is silently pruned to admit new work.

The gateway owns a separate volume and receives a fixed one-sixteenth partition of the installation allowance. Registry/model reservations use the remaining allocation; stale remote disk measurements do not pretend to provide atomic cross-volume accounting. Database, WAL and owned staging are measured, and materialized reservations are not charged twice.

The project plugin uses a private SQLite journal with a 1 GiB storage bound and indexed history. Existing JSON journals migrate with exact binding and operation identities preserved. Native tools keep their existing scope; recent views are bounded and older records remain addressable. Recovery never discards an uncertain intent to force a new request.

## Verified operating envelope

Offline Linux ARM64 fixtures cover 65,536 declarations and each accumulated registry, 65,536 temporal facts, a 65,535-dependent forward replacement, 524,288 reachable artifacts, exact 2 GiB payload framing and a combined 65,536-declaration/524,288-artifact near-2-GiB import/export. Tests use the application's 3 GiB/two-CPU container and 2 GiB compute-child address-space bound. The combined fixture imports in approximately thirteen minutes on the tested host-backed filesystem; this is a capacity check, not an interactive latency guarantee. Larger history, denser constraints, different hardware and simultaneous heavy work can exhaust the same finite envelope.

Ordinary query defaults remain one million work units and ten seconds. Cold validation of a 65,536-definition fixture needs more than that default; its explicit larger locally configured query budget succeeds, while the unchanged default returns inconclusive. Capacity settings do not silently expand query/proof authority or send the entire model to a provider. Status/page reads and small operations use bounded indexed access. The 1 TiB backup format ceiling is an acceptance bound, not a measured maximum-size recovery time.

## Capability metadata

Task examples, compact descriptions and historical check records use existing evidence/artifact, model-storage and local-maintenance budgets. Descriptions are bounded to 32 KiB; shared task evidence uses the ordinary two-million-byte artifact ceiling. No proof authority or executable schema change follows from these records. The revision-bound knowledge index is derived data and may be reconstructed transactionally without changing accepted roots. Discovery and provider disclosure remain separate; their count/byte bounds include description and dependency headers. See [capability quality](CAPABILITY_QUALITY.md).
