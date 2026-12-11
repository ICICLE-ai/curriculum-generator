#!/usr/bin/env python3
"""Student and teacher packs for a finished run (no LLM calls): re-runs each verified week's tests in the sandbox to
record what they read, then zips it. Writes <exercises>/<week>/<module>/<module>_student_pack.zip and _teacher_pack.zip
and <exercises>/student_packs.json.

    python scripts/build_student_packs.py --config configs/x.yaml --from-run <job dir>
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from digitalagedu.core.config import load_config
from digitalagedu.core.eval.load import list_finished_weeks
from digitalagedu.core.llm.main import _build_modules
from digitalagedu.core.llm.student_pack import build_student_pack, write_index


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, help="The run's YAML config")
    parser.add_argument("--run-dir", help="The run's output directory (default: output.directory from the config)")
    parser.add_argument("--from-run", help="A finished job's directory: its Phase 1 outputs and finished weeks are "
                                           "copied into the current directory first (the Tapis job)")
    args = parser.parse_args()

    config = load_config(args.config)
    run_dir = args.run_dir or config.output.directory
    if args.from_run:
        from run_pipeline import stage_phase2_rerun
        stage_phase2_rerun(args.from_run, run_dir, args.config, weeks="failed",  # "failed" keeps the finished weeks
                           timing_phase="packs")
    exercises = os.path.join(run_dir, "exercises")
    # The syllabus is only read here (it was copied with the finished weeks); the client is never called
    modules = {m.id.replace("-", "_"): m for m in _build_modules(config, {}, None, "", exercises)}
    built = []
    for week_dir in list_finished_weeks(exercises):
        module = modules.get(os.path.basename(week_dir))
        print(f"[Student Pack] {os.path.basename(week_dir)}")
        if module and build_student_pack(week_dir, [run_dir], module=module):
            built.append(module)
    write_index(exercises, built)
    print(f"[Student Pack] {len(built)} of {len(modules)} week(s) have packs")


if __name__ == "__main__":
    main()
