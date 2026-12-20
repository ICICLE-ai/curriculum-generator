"""Prints a deterministic defect baseline for an existing deck.

A legacy deck's defect count is the bar a composed renderer must beat, so
this report is a read-only Markdown summary of the slide checks: one row
per slide with a count for every rule, followed by each finding. When a
run directory is given the registry built from it is passed to the checks,
so the rules that compare slide content against run values can run too;
without one they stay off rather than guessing at values.

    python scripts/slide_baseline.py <deck.pptx> [run_dir]
"""

import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

# The repository root goes on the path so this file works when run by path,
# not only when imported as part of the package.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from pptx import Presentation  # noqa: E402

from digitalagedu.core.llm.slides.checks import RULES, Finding, check_deck  # noqa: E402
from digitalagedu.core.llm.slides.registry import ArtifactRegistry  # noqa: E402


def _counts_by_rule(findings: Sequence[Finding]) -> Dict[str, int]:
    """Counts one slide's findings per rule, with every rule present at zero.

    A fixed column set keeps slides comparable at a glance, so a rule with
    no findings shows 0 instead of a column that shifts between rows.
    """
    counts = {rule: 0 for rule in RULES}
    for finding in findings:
        if finding.rule in counts:
            counts[finding.rule] += 1
    return counts


def _cell(value: str) -> str:
    """Flattens text into one Markdown table cell.

    Findings are printed inside a table, so a raw newline or pipe from a
    shape name or message would break the row the reader is scanning.
    """
    return " ".join(str(value).split()).replace("|", "\\|")


def _render_report(by_slide: Dict[int, List[Finding]], slide_count: int) -> str:
    """Renders findings as per-slide counts followed by the findings themselves."""
    lines: List[str] = ["# Slide baseline", ""]
    lines.append("| Slide | " + " | ".join(RULES) + " | Total |")
    lines.append("| --- |" + " ---: |" * (len(RULES) + 1))

    totals = {rule: 0 for rule in RULES}
    for index in range(slide_count):
        counts = _counts_by_rule(by_slide.get(index, []))
        for rule in RULES:
            totals[rule] += counts[rule]
        row = [str(counts[rule]) for rule in RULES]
        lines.append(f"| S{index + 1} | " + " | ".join(row) + f" | {sum(counts.values())} |")

    total_row = [str(totals[rule]) for rule in RULES]
    lines.append("| Total | " + " | ".join(total_row) + f" | {sum(totals.values())} |")

    lines.extend(["", "## Findings", ""])
    findings: List[str] = []
    for index in range(slide_count):
        for finding in by_slide.get(index, []):
            findings.append(
                f"| S{index + 1} | {finding.rule} | {_cell(finding.target)} "
                f"| {_cell(finding.message)} |"
            )
    if findings:
        lines.append("| Slide | Rule | Target | Message |")
        lines.append("| --- | --- | --- | --- |")
        lines.extend(findings)
    else:
        lines.append("No findings.")
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Runs the baseline for one deck and prints the report to stdout.

    Returns 0 after printing, or 2 for a usage error, because the report
    itself is the output a caller compares and a defective deck is still a
    successful run of the baseline.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in (1, 2):
        print(
            "Usage: python scripts/slide_baseline.py <deck.pptx> [run_dir]",
            file=sys.stderr,
        )
        return 2

    registry = ArtifactRegistry.build(args[1]) if len(args) == 2 else None
    prs = Presentation(args[0])
    by_slide = check_deck(prs, registry)
    # Finding messages use characters a legacy Windows console cannot encode,
    # so the report is written as UTF-8 instead of failing part-way through.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    sys.stdout.write(_render_report(by_slide, len(prs.slides)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
