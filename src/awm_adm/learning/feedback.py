"""Checked repair context takes precedence over optional untrusted output excerpts."""

from ..engine.artifacts import digest
from ..engine.data import encode
from ..engine.diagnostics import OUTPUT_LIMIT
from ..runtime.protocol import RuntimeFault

PROFILE = "adm-repair-feedback/1"


def failure(code, *, required=None, available=None):
    return {
        "stage": "learning_repair",
        "code": code,
        "scope": "internal_repair_context",
        "message": (
            "The service could not supply complete checked repair information. "
            "This is an internal feedback problem, not a request for more source evidence. "
            "No additional provider call was sent; the private draft was not published."
        ),
        "provider_call_dispatched": False,
        **({"required_bytes": required} if required is not None else {}),
        **({"available_bytes": available} if available is not None else {}),
    }


class RepairContextUnavailable(RuntimeFault):
    def __init__(self, diagnostic):
        super().__init__(diagnostic["code"], diagnostic["message"])
        self.diagnostic = diagnostic


def pack(diagnostic, limit=OUTPUT_LIMIT):
    """Bound canonical encoded bytes without ever trimming a checked error."""
    primary = {
        "profile": PROFILE,
        "diagnostic_digest": digest(encode(diagnostic)),
        **{
            k: diagnostic[k]
            for k in ("error", "output_digest", "output_bytes", "content_digest", "trust", "truncated")
            if k in diagnostic
        },
    }
    error = diagnostic.get("error") if isinstance(diagnostic.get("error"), dict) else {}
    if diagnostic.get("omitted") or error.get("omitted"):
        return {
            "profile": PROFILE,
            "diagnostic_digest": primary["diagnostic_digest"],
            "repair_context_error": failure(
                "repair_context_unavailable",
                required=(diagnostic if diagnostic.get("omitted") else error).get("bytes"),
                available=limit,
            ),
        }
    excerpt = diagnostic.get("output_excerpt", "")

    # Account for escaping, metadata and UTF-8 bytes, not Python character count.
    def with_excerpt(end):
        return {
            **primary,
            "output_excerpt": excerpt[:end],
            "excerpt_truncated": bool(diagnostic.get("truncated")) or end < len(excerpt),
        }

    minimum = len(encode(with_excerpt(0)))
    if minimum > limit:
        return {
            "profile": PROFILE,
            "diagnostic_digest": primary["diagnostic_digest"],
            "repair_context_error": failure(
                "repair_context_capacity_exceeded", required=minimum, available=limit
            ),
        }
    lo, hi = 0, len(excerpt)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(encode(with_excerpt(mid))) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return with_excerpt(lo)


def require_complete(feedback):
    for item in feedback:
        # Older retained work may contain the all-or-nothing omission marker.
        error = item.get("error") if isinstance(item.get("error"), dict) else {}
        if item.get("omitted") or error.get("omitted"):
            marker = item if item.get("omitted") else error
            raise RepairContextUnavailable(
                failure("repair_context_unavailable", required=marker.get("bytes"), available=OUTPUT_LIMIT)
            )
        if item.get("repair_context_error"):
            raise RepairContextUnavailable(item["repair_context_error"])


def provider_request(status):
    if status == "needs_replanning":
        return {"code": "representation_revision_requested", "provider_reported": True}
    internal = status == "needs_repair_context"
    return {
        "stage": "learning_repair" if internal else "learning",
        "scope": "internal_repair_context" if internal else "source_evidence",
        "code": "repair_context_requested" if internal else "needs_evidence",
        "provider_reported": True,
        "provider_call_dispatched": True,
        "message": (
            "The learning provider requested internal repair information. "
            "This does not establish that project or source evidence is missing. "
            if internal
            else "The learning provider reported missing domain or source evidence. "
            "This is a provider report, not an independently verified evidence gap. "
        )
        + "The private draft was not published. No automatic retry was started.",
    }
