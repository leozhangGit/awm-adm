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


def select(entries, vocabulary, modules, root, budget, *, utterance="", selection=None):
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
        symbols = selection["selected_ids"]
    else:
        query = terms(utterance)
        scores = {s: len(query & terms(s)) for s in entries}
        for alias, targets in vocabulary["aliases"].items():
            score = len(query & terms(alias))
            if score:
                for target in targets:
                    if target in scores:
                        scores[target] += score * 2
        symbols = sorted(entries, key=lambda s: (-scores[s], s))[:MAX_ENTRIES]
    chosen = {}
    size = 2048
    for symbol in symbols:
        budget.tick()
        entry_size = len(encode({symbol: entries[symbol]}))
        if size + entry_size > MAX_BYTES // 2:
            continue
        chosen[symbol] = entries[symbol]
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
            if size + amount > MAX_BYTES - 32768:
                continue
            vocabulary_view[field][key] = value
            size += amount
    selected_digest = digest(encode(vocabulary_view))
    if selection is not None and selection.get("vocabulary_digest") != selected_digest:
        raise InvalidIR("Selected vocabulary differs from its captured context")
    vocabulary_complete = all(len(vocabulary_view[k]) == len(v) for k, v in vocabulary.items())
    binding = selection or {
        "profile": PROFILE,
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
    return chosen, vocabulary_view, selected_modules, binding
