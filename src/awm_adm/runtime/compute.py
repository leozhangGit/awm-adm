"""Trusted one-shot computation over immutable data or owned read-only snapshots."""

import math
import os
import resource
import socket
import sys
import time

from ..engine import Budget, Instance, validate_snapshot
from ..engine.artifacts import digest
from ..engine.conformance import validate_policy, verify_policy
from ..engine.data import encode
from ..engine.errors import ADMError, ResourceLimit
from ..engine.execution import execute, normalize_query
from ..engine.lean_backend import LeanBackend
from ..engine.results import bind_result
from ..engine.snapshots import export_instance
from .protocol import MAX_MESSAGE, RuntimeFault, dumps, loads, pack, unpack


def compute(task, *, budget=None):
    limits = task["limits"]
    budget = budget or Budget(limits["max_work"], limits["max_duration_ms"] / 1000)
    if task["operation"].startswith("teaching_"):
        from ..teaching.compute import compute as teaching_compute

        return teaching_compute(task, budget)
    if task["operation"].startswith("source_"):
        from ..sources.compute import compute as source_compute

        return source_compute(task, budget)
    if task["operation"].startswith("language_"):
        from ..language.compute import compute as language_compute

        return language_compute(task, budget)
    if task["operation"].startswith("learning_"):
        from ..learning.compute import compute as learning_compute

        return learning_compute(task, budget)
    if task["operation"] == "prepare":
        instance = (
            Instance.restore(
                unpack(task["snapshot"]),
                mode=task["mode"],
                budget=budget,
                max_versions=3,
                max_records=1,
                max_retained_bytes=4_831_838_208,
                retain_snapshot_report=True,
            )
            if task.get("snapshot") is not None
            else Instance(mode=task["mode"], budget=budget)
        )
        from .protocol import temporal_features

        if task.get("snapshot") is not None and temporal_features(unpack(task["snapshot"])):
            from ..sources.compute import projected

            projected(
                {"model": instance._model, "support": instance._support, "blobs": instance._blobs}, budget
            )
        snapshot = instance.export_snapshot(state=instance.initial_state(), budget=budget, large=True)
        return {"snapshot": pack(snapshot, budget=budget), "context": instance.info(), "work": budget.used}
    if task["operation"] in ("export", "requirements"):
        checked = validate_snapshot(unpack(task["snapshot"]), budget=budget)
        policy = (
            validate_policy(task["policy"], budget=budget)
            if task["operation"] == "requirements"
            else checked["conformance"]
        )
        verify_policy(policy, checked["model"], budget=budget)
        pinned = {
            "instance_id": task["context"]["instance_id"],
            "model": checked["model"],
            "policy": encode(policy),
            "blobs": checked["blobs"],
            "support": checked["support"],
            "lineage": checked["lineage"],
            "admission_root": checked["manifest"]["admission_root"],
        }
        snapshot = export_instance(pinned, state=checked["state"], budget=budget, large=True)
        context = {**task["context"], "conformance_root": digest(encode(policy))}
        return {"snapshot": pack(snapshot, budget=budget), "context": context, "work": budget.used}
    if task["operation"] != "query":
        raise ValueError("Unsupported compute operation")
    # Cold admission, owner checks and actual execution share the same request budget.
    try:
        checked = validate_snapshot(unpack(task["snapshot"]), budget=budget)
    except ResourceLimit as error:
        result = {"status": "inconclusive", "error": error.as_dict(), "guarantee": None, "work": budget.used}
        bind_result(task["context"]["theory_version"], task["query"], result, [])
        return result
    model = checked["model"]
    context = task["context"]
    if context["theory_version"] != model.version or context["support_root"] != digest(
        encode(checked["support"])
    ):
        raise ValueError("Pinned model context does not match checked snapshot")
    from ..sources.compute import query as source_query

    try:
        result = source_query(checked, task["query"], limits, budget, context=task["context"])
    except ResourceLimit as error:
        result = bind_result(
            model.version,
            task["query"],
            {"status": "inconclusive", "error": error.as_dict(), "work": budget.used},
            [],
        )
    except ADMError as error:
        result = bind_result(
            model.version,
            task["query"],
            {"status": "needs_input", "error": error.as_dict(), "work": budget.used},
            [],
        )
    if result is not None:
        return result
    query = normalize_query(task["query"], limits)
    lean = LeanBackend(task["lean_executable"]) if task.get("lean_executable") else None
    explain = (lambda _uid: task["explanation"]) if "explanation" in task else None
    return execute(model, query, limits, budget=budget, lean=lean, explain=explain)


def main():
    started = time.monotonic()
    budget = None
    try:
        from .handles import decode_task

        envelope = loads(sys.stdin.buffer.read(MAX_MESSAGE + 1))
        task = envelope["task"]
        seconds = math.ceil(task["limits"]["max_duration_ms"] / 1000) + 2
        resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
        file_limit = max(MAX_MESSAGE, envelope.get("output", {}).get("archive_limit", MAX_MESSAGE))
        resource.setrlimit(resource.RLIMIT_FSIZE, (file_limit, file_limit))
        resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
        if sys.platform == "linux":
            # Lean's bundled runtime needs more than 1 GiB of virtual address
            # space even for a tiny proof. RSS is also bounded by the app cgroup.
            resource.setrlimit(resource.RLIMIT_AS, (2_147_483_648, 2_147_483_648))

        def denied(*args, **kwargs):
            raise RuntimeError("Local computation cannot open network connections")

        socket.socket.connect = denied
        socket.create_connection = denied
        socket.getaddrinfo = denied
        # Parent-death signal also bounds orphaned work after an app SIGKILL on Linux.
        if sys.platform == "linux":
            import ctypes
            import signal

            parent = int(sys.argv[1])
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)
            if os.getppid() != parent:
                return 1
        from .output import sink

        budget = Budget(task["limits"]["max_work"], task["limits"]["max_duration_ms"] / 1000)
        with decode_task(envelope, budget=budget) as task, sink(envelope.get("output")):
            response = {"ok": True, "value": compute(task, budget=budget)}
    except ResourceLimit as error:
        # Only receiver-authored classifications and numeric work accounting
        # cross this boundary, never source/provider content from an exception.
        reasons = {
            "Computation budget exhausted": "local_budget",
            "Library retention limit reached; export or create another instance": "adapter_retention",
            "Snapshot exceeds its payload allowance": "snapshot_payload",
            "Snapshot closure exceeds limits": "snapshot_closure",
            "Streamed snapshot artifact count exceeds limit": "artifact_count",
            "Streamed snapshot payload exceeds limit": "snapshot_payload",
            "Streamed snapshot archive exceeds limit": "snapshot_archive",
            "Structural document exceeds byte limit": "structural_bytes",
        }
        response = {
            "ok": False,
            "error": error.code,
            "diagnostic": {
                "reason": reasons.get(str(error), "local_capacity"),
                "work": budget.used if budget else 0,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                **{
                    k: v
                    for k, v in error.context.items()
                    if k in {"work_limit", "time_limit_ms"} and type(v) is int and v >= 0
                },
                **({"exhausted": error.context["exhausted"]} if error.context.get("exhausted") else {}),
            },
        }
    except ADMError as error:
        response = {"ok": False, "error": error.code}
    except RuntimeFault as error:
        response = {"ok": False, "error": error.code}
    except Exception:
        response = {"ok": False, "error": "invalid_compute_input"}
    sys.stdout.buffer.write(dumps(response))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
