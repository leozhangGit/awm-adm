"""Bounded language disclosure; never the scope of model consistency checking."""

import re

from ..engine.artifacts import digest
from ..engine.data import encode
from ..engine.errors import InvalidIR
from .models import Vocabulary

PROFILE = "adm-language-selection/1"
MAX_ENTRIES = 256
MAX_BYTES = 262144


def terms(text):
    return set(re.findall(r"[a-z0-9]+", text.casefold()))


def select(
    entries,
    vocabulary,
    modules,
    root,
    budget,
    *,
    utterance="",
    selection=None,
    max_bytes=MAX_BYTES,
    discovery=None,
    dependencies=None,
):
    max_bytes = (selection or {}).get("context_bytes", max_bytes)
    if type(max_bytes) is not int or not 1024 <= max_bytes <= MAX_BYTES:
        raise InvalidIR("Invalid language disclosure byte bound")
    all_symbols = set(entries)
    if selection is not None:
        if (
            not isinstance(selection, dict)
            or selection.get("profile") != PROFILE
            or selection.get("theory_root") != root
            or selection.get("available_count") != len(entries)
            or not isinstance(selection.get("selected_ids"), list)
            or len(selection["selected_ids"]) > MAX_ENTRIES
            or len(set(selection["selected_ids"])) != len(selection["selected_ids"])
            or not set(selection["selected_ids"]) <= all_symbols
        ):
            raise InvalidIR("Language selection no longer matches its pinned model")
        if (
            selection.get("capability_discovery") is not None
            and selection["capability_discovery"]["binding"] != discovery
        ):
            raise InvalidIR("Capability descriptions changed since interpretation")
        symbols = selection["selected_ids"]
    else:
        query = terms(utterance)
        exact = set(re.findall(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+", utterance.casefold()))
        scores = {}
        for s, entry in entries.items():
            budget.tick()
            scores[s] = len(query & terms(s))
            if entry.get("capability"):
                scores[s] += 2 * len(query & terms(encode(entry["capability"]).decode()))
            if s.casefold() in exact:
                scores[s] += 1000000
        for alias, targets in vocabulary["aliases"].items():
            score = len(query & terms(alias))
            if score:
                for target in targets:
                    if target in scores:
                        scores[target] += score * 2
        symbols = sorted(entries, key=lambda s: (-scores[s], s))[:MAX_ENTRIES]
    roots = list(symbols)
    if dependencies and selection is None:
        symbols = []
        seen = set()
        for symbol in roots:
            closure = [symbol, *sorted(dependencies(symbol))]
            for dep in closure:
                budget.tick()
                if dep in entries and dep not in seen and len(symbols) < MAX_ENTRIES:
                    seen.add(dep)
                    symbols.append(dep)
    chosen = {}
    size = min(2048, max_bytes // 8)
    for symbol in symbols:
        budget.tick()
        entry = entries[symbol]
        entry_size = len(encode({symbol: entry}))
        if size + entry_size > max_bytes // 2 and "capability" in entry:
            # Optional prose must not suppress a usable executable interface.
            entry = {k: v for k, v in entry.items() if k != "capability"}
            entry["capability_omitted"] = "disclosure_byte_bound"
            entry_size = len(encode({symbol: entry}))
        if size + entry_size > max_bytes // 2:
            continue
        chosen[symbol] = entry
        size += entry_size
    if selection is not None and set(chosen) != set(symbols):
        raise InvalidIR("Selected language headers exceed their captured disclosure bound")
    selected_modules = sorted({s.rsplit(".", 1)[0] for s in chosen})
    vocabulary_view = Vocabulary().model_dump()
    selected = set(chosen) | set(selected_modules)
    for field, values in vocabulary.items():
        for key, value in values.items():
            budget.tick()
            if (field == "aliases" and not set(value) <= selected) or (
                field != "aliases" and key not in chosen
            ):
                continue
            amount = len(encode({key: value}))
            if size + amount > max_bytes - min(32768, max_bytes // 8):
                continue
            vocabulary_view[field][key] = value
            size += amount
    selected_digest = digest(encode(vocabulary_view))
    if selection is not None and selection.get("vocabulary_digest") != selected_digest:
        raise InvalidIR("Selected vocabulary differs from its captured context")
    vocabulary_complete = all(len(vocabulary_view[k]) == len(v) for k, v in vocabulary.items())
    binding = selection or {
        "profile": PROFILE,
        **({"context_bytes": max_bytes} if max_bytes != MAX_BYTES else {}),
        "theory_root": root,
        "available_count": len(entries),
        "selected_ids": list(chosen),
        "complete": len(chosen) == len(entries) and vocabulary_complete,
        "declarations_complete": len(chosen) == len(entries),
        "vocabulary_complete": vocabulary_complete,
        "vocabulary_digest": selected_digest,
        "vocabulary_counts": {
            k: {"available": len(v), "selected": len(vocabulary_view[k])} for k, v in vocabulary.items()
        },
        "filter_digest": digest(encode({"utterance": utterance})),
        "meaning": "Selected language context only; local validation checks the complete accepted model",
    }
    if discovery is not None and selection is None:
        absent = sorted(
            {d for s in chosen for d in (dependencies(s) if dependencies else []) if d not in chosen}
        )
        binding["capability_discovery"] = {
            "binding": discovery,
            "scanned": len(entries),
            "matched": sum(score > 0 for score in scores.values()),
            "selected": len(chosen),
            "described": sum("capability" in v for v in chosen.values()),
            "descriptions_omitted": sum("capability_omitted" in v for v in chosen.values()),
            "omitted": len(entries) - len(chosen),
            "dependencies_complete": not absent,
            "missing_dependency_count": len(absent),
            "omission_reason": "count_or_byte_bound" if len(chosen) < len(entries) else None,
            "meaning": "Local lexical discovery, not semantic completeness. Missing metadata and omitted candidates do not establish unsupported capability.",
        }
    return chosen, vocabulary_view, selected_modules, binding
