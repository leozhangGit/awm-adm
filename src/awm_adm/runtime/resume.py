"""Resume a cold-checked owned revision without constructing unrelated origins."""

from threading import RLock

from ..engine import Instance
from ..engine.artifact_views import copy_blobs
from ..engine.data import encode, thaw


def owned_instance(checked, context, receipt_sequence):
    # This internal adapter accepts the result of validate_snapshot, never public
    # JSON or provider objects. It preserves exactly the provenance just checked.
    instance = Instance.__new__(Instance)
    instance._lock = RLock()
    instance._instance_id = context["instance_id"]
    instance._model = checked["model"]
    instance._models = {instance._model.version: instance._model}
    instance._mode = context["mode"]
    instance._policy = encode(checked["conformance"])
    instance._epoch = context["policy_epoch"]
    instance._sequence = receipt_sequence - 1
    instance._blobs = copy_blobs(checked["blobs"])
    instance._support = dict(checked["support"])
    instance._lineage = thaw(checked["lineage"])
    instance._initial_state = checked["state"]
    instance._snapshot_report = (instance._model.version, checked["manifest"]["admission_root"])
    instance._receipts, instance._results = {}, {}
    # This one-shot adapter has no retained run history. Durable admission and
    # publication are separately charged against captured service capacities.
    instance._max_versions = 3
    instance._max_records = 1
    instance._max_bytes = 4_831_838_208
    return instance
