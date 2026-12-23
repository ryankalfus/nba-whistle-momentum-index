"""Write the page's track record, ``forecast/data/record.json``, from the one scoring run (``score_test.py``)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def percent(value: float, digits=0) -> str:
    return f"{100 * value:.{digits}f}%"


def versus_average(skill: float) -> str:
    return f"{percent(abs(skill), 1)} {'better' if skill >= 0 else 'worse'}"


def record(result: dict) -> dict:
    rows = result["page"]
    names = [r["season"].replace("-", "–") for r in rows]
    n = sum(r["possessions"] for r in rows)
    low, high = ([r["deciles"][i] for r in rows] for i in (0, -1))

    def pooled(bins, key):
        return sum(b[key] * b["n"] for b in bins) / sum(b["n"] for b in bins)
    middle = [r["deciles"][i]["p"] for r in rows for i in (1, -2)]
    statements = [
        f"Checked on {n:,} possessions from {names[0]} and {names[1]}, in games whose records passed the study’s quality "
        "checks (the 2025–26 playoffs only up to May 9). Each season was forecast by a model, and with player ratings, that "
        "stopped before it began. The model on this page was then trained again with both seasons added, so its own test is "
        "still to come.",
        f"Here is how the percentages held up. The tenth of possessions with the lowest forecasts averaged {percent(pooled(low, 'p'))}, and "
        f"{percent(pooled(low, 'y'))} had a foul. The highest tenth averaged {percent(pooled(high, 'p'))}, and {percent(pooled(high, 'y'))} had one. "
        + " ".join(f"Over all of {name}, the average forecast was {percent(r['mean_forecast'], 1)} and fouls came on {percent(r['foul_rate'], 1)}."
                   for name, r in zip(names, rows)),
        f"A single foul is mostly unpredictable: most forecasts sit between {percent(min(middle))} and {percent(max(middle))}. On the "
        f"standard score for forecasts like these (log loss), it was {versus_average(rows[0]['skill'])} than always saying the "
        f"average chance in {names[0]} and {versus_average(rows[1]['skill'])} in {names[1]}; 100% would be perfect.",
        "It forecasts what gets called. It says nothing about whether a call was right or what a referee was thinking.",
        "The 2026–27 season is being kept for one final test, so this page never counts its own hits and misses on this "
        "season’s games.",
    ]
    calibration = [{"name": name, "bins": [{k: round(b[k], 4) if k != "n" else b[k] for k in ("p", "y", "n")} for b in r["deciles"]]}
                   for name, r in zip(names, rows)]
    top = max(max(b["p"], b["y"]) for c in calibration for b in c["bins"])
    return {"statements": statements, "calibration": calibration, "axis_max": round(-(-top // .1) * .1, 1)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(record(json.loads(args.results.read_text())), ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    main()
