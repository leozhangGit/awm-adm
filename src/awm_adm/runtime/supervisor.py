"""Bounded process supervision with group termination and a clean environment."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import weakref
from threading import BoundedSemaphore, Lock

from ..engine.errors import ADMError
from ..operations.metrics import Metrics
from .protocol import MAX_MESSAGE, RuntimeFault, dumps, loads


class Supervisor:
    def __init__(self, capacity=2, *, store=None):
        self.store = store
        self.metrics = Metrics()
        self._slots = BoundedSemaphore(capacity)
        self._lock = Lock()
        self._processes = {}
        self._cancelled_scopes = set()
        self._closed = False
        self._outputs = []

    @staticmethod
    def _kill(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()

    def cancel_scope(self, scope):
        with self._lock:
            self._cancelled_scopes.add(scope)
            for process, owner in self._processes.items():
                if owner == scope:
                    self._kill(process)

    def run(self, task, *, cancel=None, scope=None):
        scope = scope or task.get("context", {}).get("instance_id")
        started = time.monotonic()
        status = "ok"
        consumed = None
        if not self._slots.acquire(blocking=False):
            self.metrics.record("busy", 0)
            raise RuntimeFault("busy", "Local compute capacity is occupied")
        process = None
        stage = None
        maintenance = lease = None
        try:
            from ..capacity.maintenance import LocalLimits, begin
            from .handles import encode_task

            if isinstance(task["limits"], LocalLimits):
                if self.store is None:
                    raise RuntimeFault("invalid_input", "Local maintenance needs an owned store")
                maintenance, lease = begin(self.store, task["limits"].maintenance)
                task = {
                    **task,
                    "limits": {
                        **task["limits"],
                        "max_work": lease["lease_work"],
                        "max_duration_ms": lease["lease_ms"],
                    },
                }

            envelope = encode_task(task)
            from .output import required as output_required

            if (
                self.store is not None
                and task.get("operation")
                in {
                    "learning_admit",
                    "source_admit",
                    "source_dispute",
                    "source_coverage",
                    "requirements",
                    "prepare",
                    "export",
                    "language_reconcile_vocabulary",
                }
                and output_required(self.store, task)
            ):
                from ..capacity.policy import CapacityPolicy
                from .output import OutputStage

                policy = CapacityPolicy.restore(lease["policy"]) if lease else self.store.capacity_policy
                stage = OutputStage(
                    self.store, scope, policy, prepare_publication=task["operation"] != "export"
                )
                envelope["output"] = stage.descriptor
            data = dumps(envelope)
            timeout = task["limits"]["max_duration_ms"] / 1000 + 2
            with (
                tempfile.TemporaryDirectory(prefix="awm-adm-compute-") as directory,
                tempfile.TemporaryFile() as output,
                tempfile.TemporaryFile() as input_file,
            ):
                input_file.write(data)
                input_file.seek(0)
                environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "TMPDIR": directory}
                with self._lock:
                    if scope is not None and scope in self._cancelled_scopes:
                        raise RuntimeFault("gone", "Model compute authority was revoked")
                    if self._closed:
                        raise RuntimeFault("stopped", "Compute supervisor is stopping")
                    process = subprocess.Popen(
                        [sys.executable, "-I", "-m", "awm_adm.runtime.compute", str(os.getpid())],
                        stdin=input_file,
                        stdout=output,
                        stderr=subprocess.DEVNULL,
                        cwd=directory,
                        env=environment,
                        start_new_session=True,
                    )
                    self._processes[process] = scope
                deadline = time.monotonic() + timeout
                while True:
                    if cancel is not None and cancel.is_set():
                        raise RuntimeFault("cancelled", "Local attempt was cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeFault("resource_exhausted", "Local computation exceeded its deadline")
                    try:
                        process.wait(timeout=min(remaining, 0.1))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if process.returncode:
                    raise RuntimeFault(
                        "compute_failed", "Local computation stopped without a complete result"
                    )
                output.seek(0)
                response = loads(output.read(MAX_MESSAGE + 1))
                if not response.get("ok"):
                    fault = RuntimeFault(response["error"], "Local checking could not complete the operation")
                    diagnostic = response.get("diagnostic")
                    if (
                        isinstance(diagnostic, dict)
                        and diagnostic.get("reason")
                        in {
                            "local_budget",
                            "adapter_retention",
                            "snapshot_payload",
                            "snapshot_closure",
                            "artifact_count",
                            "snapshot_archive",
                            "structural_bytes",
                            "local_capacity",
                        }
                        and all(
                            type(diagnostic.get(k)) is int and diagnostic[k] >= 0
                            for k in ("work", "elapsed_ms")
                        )
                    ):
                        fault.local_diagnostic = {k: diagnostic[k] for k in ("reason", "work", "elapsed_ms")}
                        fault.local_diagnostic.update(
                            {
                                k: diagnostic[k]
                                for k in ("work_limit", "time_limit_ms")
                                if type(diagnostic.get(k)) is int and diagnostic[k] >= 0
                            }
                        )
                        exhausted = diagnostic.get("exhausted")
                        if (
                            isinstance(exhausted, list)
                            and exhausted
                            and all(v in {"work", "time"} for v in exhausted)
                        ):
                            fault.local_diagnostic["exhausted"] = exhausted
                    raise fault
                value = response["value"]
                consumed = value.get("work") if isinstance(value, dict) else None
                if stage is not None:
                    from ..engine.budget import Budget

                    if type(consumed) is not int or not 0 <= consumed < task["limits"]["max_work"]:
                        raise RuntimeFault("invalid_result", "Missing or exhausted snapshot work accounting")
                    remaining_ms = task["limits"]["max_duration_ms"] - int(
                        (time.monotonic() - started) * 1000
                    )
                    if remaining_ms <= 0:
                        raise RuntimeFault(
                            "resource_exhausted", "Local output validation exceeded its deadline"
                        )
                    supervisor = self

                    class OutputBudget(Budget):
                        def tick(self, amount=1):
                            if cancel is not None and cancel.is_set():
                                raise RuntimeFault("cancelled", "Local output staging was cancelled")
                            with supervisor._lock:
                                if supervisor._closed or scope in supervisor._cancelled_scopes:
                                    raise RuntimeFault("gone", "Local output authority was revoked")
                            super().tick(amount)

                    output_budget = OutputBudget(task["limits"]["max_work"] - consumed, remaining_ms / 1000)
                    value = stage.decode(value, budget=output_budget)
                    value["work"] = consumed + output_budget.used
                    stage = None
                    from .output import StagedSnapshot

                    def remember(item):
                        if isinstance(item, StagedSnapshot):
                            self._outputs.append(weakref.ref(item))
                        elif isinstance(item, dict):
                            for child in item.values():
                                remember(child)
                        elif isinstance(item, list):
                            for child in item:
                                remember(child)

                    with self._lock:
                        self._outputs = [ref for ref in self._outputs if ref() is not None]
                        remember(value)
                consumed = value.get("work") if isinstance(value, dict) else None
                return value
        except ADMError as error:
            status = error.code
            raise RuntimeFault(error.code, "Owned output validation could not complete") from error
        except RuntimeFault as error:
            status = error.code
            raise
        except BaseException:
            status = "other_failure"
            raise
        finally:
            self.metrics.record(
                status, time.monotonic() - started, task.get("limits", {}).get("max_work", 0), consumed
            )
            if process is not None:
                # Kill the complete group, including any compiler descendant, even
                # if the Python child has already exited.
                self._kill(process)
                with self._lock:
                    self._processes.pop(process, None)
            try:
                if stage is not None:
                    stage.close()
            finally:
                self._slots.release()
            if maintenance is not None and lease is not None:
                elapsed = min(lease["lease_ms"], max(1, int((time.monotonic() - started) * 1000)))
                complete_count = (
                    type(consumed) is int and 0 <= consumed <= lease["lease_work"] and status == "ok"
                )
                maintenance.finish(
                    lease["id"],
                    lease["lease"],
                    work=consumed if complete_count else lease["lease_work"],
                    milliseconds=elapsed,
                    checkpoint={"phase": task["operation"], "outcome": status},
                )

    def close(self):
        with self._lock:
            self._closed = True
            for process in self._processes:
                self._kill(process)
            for ref in self._outputs:
                if (value := ref()) is not None:
                    value.close()
            self._outputs.clear()
