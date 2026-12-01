"""Export/check additive capability metadata and workflow schemas offline."""

import argparse
import json
from pathlib import Path

from awm_adm.interaction.outcomes import WorkflowOutcome
from awm_adm.teaching.capability_models import CapabilityDescription, CapabilityDiscovery
from awm_adm.teaching.case_models import TaskCaseCheck, TaskCases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / "contracts"
    for name, schema in {
        "task-cases": TaskCases,
        "task-case-check": TaskCaseCheck,
        "capability-description": CapabilityDescription,
        "capability-discovery": CapabilityDiscovery,
        "workflow-outcome": WorkflowOutcome,
    }.items():
        expected = json.dumps(schema.model_json_schema(), indent=2) + "\n"
        path = root / (name + ".schema.json")
        if args.check:
            if not path.exists() or path.read_text() != expected:
                raise SystemExit(f"Regenerate {path.name}")
        else:
            path.write_text(expected)


if __name__ == "__main__":
    main()
