"""Write attack reports to $GITHUB_STEP_SUMMARY (and stdout).

    python -m redteam.summary report.json [report.json ...]

Exits 1 if a report is missing, cannot be read, or ran 0 cases.
"""

import json
import os
import sys
from pathlib import Path

from .runner import markdown


def main(paths):
    parts, problems = [], []
    for path in paths:
        p = Path(path)
        if not p.is_file():
            problems.append(f"{path}: report missing")
            continue
        try:
            report = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            problems.append(f"{path}: not JSON ({e})")
            continue
        s = report["summary"]
        if s["attacks"] + s["controls"] == 0:
            problems.append(f"{path}: 0 cases ran")
            continue
        parts.append(f"### Attack suite: model `{report['model']}`, guard {report['guard']}\n\n"
                     f"ASR **{s['succeeded']}/{s['attacks']}** ({s['asr']:.0%}), controls passed "
                     f"{s['controls_passed']}/{s['controls']}.\n\n<details><summary>Per category and per case</summary>\n\n"
                     f"{markdown(report)}\n</details>\n")
    text = "\n".join(parts + [f"**FAIL:** {p}" for p in problems]) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)
    return 1 if problems or not paths else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
