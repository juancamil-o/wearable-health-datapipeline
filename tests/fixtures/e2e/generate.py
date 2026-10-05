"""
Generates the end-to-end fixture dataset in `source/` (DECISIONS.md D-006 A-15a, D-007 A-28, D-024).

The output is versioned; re-run this script only to change the dataset, then commit both:

    uv run python tests/fixtures/e2e/generate.py

Shape: 4 participants (P001, P002 chronotype A; P003, P004 chronotype B) × the 28 study days.
Per participant and day: one survey row, one sleep session (23:00 → 06:00, the base fixture's five
stages) and minutes of steps and heart rate: every minute on the first two days (full coverage, so
the coverage-gated metrics have valid days), 60 minutes on the other days, 00:00–00:29 and 12:00–12:29
(below MIN_DAY_COVERAGE: STP-10 / HR-12 flag those 104 participant-days). Asleep minutes (23:00–05:59)
have 0–1 steps, awake minutes 0–30. Values vary minute to minute, so the clean part trips no rule.

Injected defects (one per family; expected counts in test_end_to_end.py):
  PAR-02  P002 appears twice in participants.csv, identically            → 1 row removed
  SUR-01  a survey row for P999, who is not enrolled                      → 1 row quarantined
  STP-11  every steps record of P003 tagged `_unit = steps_per_hour`      → 4,440 rows converted
  STP-08  P001 steps 5,000 on 2026-01-10 12:00 (above the hard maximum)   → 1 row quarantined
  HR-07   P002 heart rate 2026-01-12 00:05 repeated with another value    → 1 row removed
  HR-11   P004 heart rate 73 bpm for 30 minutes on 2026-01-15 00:00–00:29 → 30 rows quarantined
  SLP-11  P004 restlessness 1.5 on 2026-01-20                             → set to NULL + flag
"""

import csv
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent / "source"
PARTICIPANTS = {"P001": "A", "P002": "A", "P003": "B", "P004": "B"}
DAYS = [date(2026, 1, 8) + timedelta(days=i) for i in range(28)]
FULL_DAYS = DAYS[:2]
ISO = "%Y-%m-%dT%H:%M:%S"


def device(pid: str) -> str:
    n = int(pid[1:])
    return f"FBT-{n:04d}-{'ABCD'[n - 1] * 8}"


def minutes(day: date):
    midnight = datetime.combine(day, time())  # naive: source timestamps are study-local
    if day in FULL_DAYS:
        yield from (midnight + timedelta(minutes=m) for m in range(1440))
        return
    for start in (midnight, midnight + timedelta(hours=12)):
        yield from (start + timedelta(minutes=m) for m in range(30))


def write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def write_json(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records, indent=0) + "\n", encoding="utf-8")


def session(pid: str, day: date) -> dict:
    t = datetime.combine(day, time())
    bounds = [
        (-60, 60, "light"),
        (60, 120, "deep"),
        (120, 180, "rem"),
        (180, 360, "light"),
        (360, 390, "awake"),
    ]
    stages = [
        {
            "stage": s,
            "start_time": (t + timedelta(minutes=a)).strftime(ISO) + ".000",
            "end_time": (t + timedelta(minutes=b)).strftime(ISO) + ".000",
            "duration_min": b - a,
        }
        for a, b, s in bounds
    ]
    return {
        "participant_id": pid,
        "date": day.isoformat(),
        "sleep_onset": stages[0]["start_time"],
        "sleep_end": stages[3]["end_time"],
        "efficiency_pct": 93.3,
        "restlessness": 1.5 if (pid, day) == ("P004", date(2026, 1, 20)) else 0.1,
        "stages": stages,
    }


def main() -> None:
    n = {pid: int(pid[1:]) for pid in PARTICIPANTS}
    people = [
        [
            pid,
            device(pid),
            30 + n[pid],
            160 + 5 * n[pid],
            "female" if n[pid] % 2 else "male",
            c,
            185,
        ]
        for pid, c in PARTICIPANTS.items()
    ]
    people.insert(2, list(people[1]))  # PAR-02: P002 twice, identically
    write_csv(
        OUT / "participants" / "participants.csv",
        [
            "participant_id",
            "device_id",
            "age",
            "height_cm",
            "gender",
            "chronotype",
            "max_heart_rate",
        ],
        people,
    )
    write_csv(
        OUT / "health_summaries" / "device_metadata.csv",
        [
            "participant_id",
            "device_id",
            "wear_site",
            "calibration_date",
            "firmware_version",
            "device_label",
        ],
        [
            [
                pid,
                device(pid),
                "wrist_dominant",
                "2025-12-20",
                "2.2.0",
                f"Fitbit Charge 5 · fw2.2.0 · SN:{device(pid)}",
            ]
            for pid in PARTICIPANTS
        ],
    )
    surveys = [
        [
            pid,
            d.isoformat(),
            1 + (i + n[pid]) % 5,
            1 + (i * 2 + n[pid]) % 5,
            (i + 3 * n[pid]) % 11,
            1 + (i * 3) % 5,
        ]
        for pid in PARTICIPANTS
        for i, d in enumerate(DAYS)
    ]
    surveys.append(["P999", "2026-01-08", 3, 3, 5, 3])  # SUR-01
    write_csv(
        OUT / "health_summaries" / "wellness_survey.csv",
        [
            "participant_id",
            "date",
            "fatigue_score",
            "stress_score",
            "readiness_score",
            "sleep_quality_score",
        ],
        surveys,
    )

    for pid in PARTICIPANTS:
        folder = OUT / "wearable_events" / pid
        write_json(folder / "sleep.json", [session(pid, d) for d in DAYS])
        steps, hr = [], []
        for i, d in enumerate(DAYS):
            for k, ts in enumerate(minutes(d)):
                asleep = ts.hour >= 23 or ts.hour < 6
                value = (
                    (k + i + n[pid]) % 2 if asleep else (k * 7 + i * 3 + n[pid]) % 31
                )
                if (pid, ts) == (
                    "P001",
                    datetime.combine(date(2026, 1, 10), time(12, 0)),
                ):
                    value = 5000  # STP-08
                record = {
                    "timestamp": ts.strftime(ISO),
                    "steps": value,
                    "participant_id": pid,
                }
                if (
                    pid == "P003"
                ):  # STP-11: steps per hour (values stay ≥ 60 × per minute)
                    record = {**record, "steps": value * 60, "_unit": "steps_per_hour"}
                steps.append(record)
                bpm = (52 if asleep else 70) + (k * 3 + i + n[pid]) % 11
                if pid == "P004" and d == date(2026, 1, 15) and ts.hour == 0:
                    bpm = 73  # HR-11: a 30-minute stuck run
                hr.append(
                    {
                        "timestamp": ts.strftime(ISO),
                        "heart_rate_bpm": bpm,
                        "participant_id": pid,
                    }
                )
                if (pid, ts) == (
                    "P002",
                    datetime.combine(date(2026, 1, 12), time(0, 5)),
                ):
                    hr.append(
                        {**hr[-1], "heart_rate_bpm": bpm + 1}
                    )  # HR-07: conflicting duplicate
        write_json(folder / "steps.json", steps)
        write_json(folder / "heart_rate.json", hr)


if __name__ == "__main__":
    main()
