#!/usr/bin/env python3
"""Manual or weekly live smoke. CI does not call a hosted model from here.

The every-PR smoke is tests/test_eval_answer_only.py (fixture, no network).
The ~30-question live command is in
docs/evals/longmemeval/500_run/RUNBOOK.md.
"""
from __future__ import annotations

import os
import sys


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("CI") == "true":
        print("live ~30-question smoke is manual or weekly; CI runs the fixture only")
        return 0
    if "--live" not in argv:
        print(
            "live ~30-question smoke is manual or weekly. "
            "See docs/evals/longmemeval/500_run/RUNBOOK.md."
        )
        return 0
    print(
        "This entrypoint does not call a hosted model. "
        "Run the --limit 30 command in the LongMemEval RUNBOOK on the operator machine."
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
