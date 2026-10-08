#!/usr/bin/env bash
# Operational scenarios of the audit (analysis/3_audit/findings.md AUD-01, AUD-02, AUD-03),
# run through the CLI on copies of the e2e fixture dataset in a temporary folder.
#
#   bash analysis/3_audit/scripts/scenarios.sh
#
# The output states what happened; findings.md records it for commit 8e53ab1 (before the audit)
# and for the audited code. Nothing under data/ is touched.
set -u
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PIPELINE=(uv run --project "$REPO" --frozen env PYTHONPATH="$REPO/src" python -m pipeline.cli)
E2E="$REPO/tests/fixtures/e2e/source"
manifest() { python3 -c "import json,sys;m=json.load(open(sys.argv[1]));print($2)" "$1/_manifest.json"; }

echo "== AUD-01: two daily runs started together =="
L="$WORK/lake1"
"${PIPELINE[@]}" run --full-refresh --source "$E2E" --lake "$L" 2>/dev/null
FULL=$(manifest "$L" "m['run_id']")
"${PIPELINE[@]}" run --run-date 2026-01-15 --source "$E2E" --lake "$L" 2>/dev/null & A=$!
"${PIPELINE[@]}" run --run-date 2026-01-30 --source "$E2E" --lake "$L" 2>/dev/null & B=$!
wait $A; EA=$?; wait $B; EB=$?
echo "exit codes: run 01-15 → $EA, run 01-30 → $EB"
python3 - "$L" "$FULL" <<'PY'
import collections, json, sys
lake, full = sys.argv[1], sys.argv[2]
parts = json.load(open(f"{lake}/_manifest.json"))["tables"]["gold_daily_participant"]
by = collections.defaultdict(list)
for k, p in sorted(parts.items()):
    rid = p.split("run_id=")[1].split("/")[0]
    by["full refresh" if rid == full else rid].append(k.split("=")[1])
for rid, days in by.items():
    print(f"  {rid}: {len(days)} daily partitions ({days[0]} .. {days[-1]})")
PY
echo "(expected: every run that exited 0 owns its 4 partitions; a refused run exits 1)"

echo
echo "== AUD-02: a week written by a run that did not publish =="
L="$WORK/lake2"; S="$WORK/src2"; cp -R "$E2E" "$S"
SURVEY="$S/health_summaries/wellness_survey.csv"
"${PIPELINE[@]}" run --full-refresh --source "$S" --lake "$L" 2>/dev/null
sed -i.bak 's/^P001,2026-01-09,3,4,4,4$/P001,2026-01-09,3,4,9,4/' "$SURVEY"
"${PIPELINE[@]}" run --full-refresh --until gold --source "$S" --lake "$L" 2>/dev/null
mv "$SURVEY.bak" "$SURVEY"   # back to the content of version 1
"${PIPELINE[@]}" run --full-refresh --source "$S" --lake "$L" 2>/dev/null
echo "week 1 versions on disk: $(ls "$L/gold/gold_weekly_participant/study_week=1" | tr '\n' ' ')"
echo "manifest week 1 → $(manifest "$L" "m['tables']['gold_weekly_participant']['study_week=1']")"
echo "(expected: the manifest still points at snapshot_version=1)"

echo
echo "== AUD-03: one participant's heart-rate sensor stuck for 300 minutes =="
L="$WORK/lake3"; S="$WORK/src3"; cp -R "$E2E" "$S"
"${PIPELINE[@]}" run --full-refresh --source "$S" --lake "$L" 2>/dev/null
python3 - "$S/wearable_events/P002/heart_rate.json" <<'PY'
import json, sys
records = json.load(open(sys.argv[1]))
for r in records[-300:]:
    r["heart_rate_bpm"] = 64
json.dump(records, open(sys.argv[1], "w"))
print(f"P002: 300 of {len(records)} records stuck ({300 / len(records):.1%} of the file)")
PY
BEFORE=$(manifest "$L" "m['run_id']")
"${PIPELINE[@]}" run --run-date 2026-02-04 --source "$S" --lake "$L" 2>/dev/null
echo "daily run exit code: $?"
echo "published for the other participants: $([ "$BEFORE" != "$(manifest "$L" "m['run_id']")" ] && echo yes || echo no)"
echo "(expected: exit 0 and yes; the stuck minutes are quarantined by HR-11)"
