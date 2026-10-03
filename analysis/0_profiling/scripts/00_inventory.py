"""
00 - File inventory against the pinned manifest and the expected layout.

Purpose:  Check that data/raw/ is an exact copy of the S3 snapshot pinned in
          data/raw_manifest.json (same keys, sizes and MD5/ETag), and compare
          what exists with the inventory the data dictionary implies
          (3 CSV files + 50 participant folders x 3 JSON files). Flags missing
          and unexpected files and folders. Exits non-zero if disk and manifest
          disagree, so `make profile` stops (PROFILING_PLAN.md, "Pinned snapshot").
Inputs:   data/raw_manifest.json, every file under data/raw/
Outputs:  analysis/0_profiling/output/00_inventory/inventory.csv  (one row per path)
          analysis/0_profiling/output/00_inventory/summary.json
Findings: INV-01, INV-02
"""

import csv
import hashlib
import json
import sys

from config import (CSV_FILES, JSON_PATH_TEMPLATE, JSON_SOURCES, MANIFEST_PATH,
                    OUTPUT_DIR, PARTICIPANT_IDS, RAW_DIR, S3_PREFIX)

OUT = OUTPUT_DIR / "00_inventory"


def md5(path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def expected_paths() -> set[str]:
    paths = set(CSV_FILES.values())
    for pid in PARTICIPANT_IDS:
        for source in JSON_SOURCES:
            paths.add(JSON_PATH_TEMPLATE.format(participant_id=pid, source=source))
    return paths


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_hash = hashlib.sha256(MANIFEST_PATH.read_bytes()).hexdigest()

    # Manifest keys are relative to S3_PREFIX; keys ending in "/" are folder markers.
    in_manifest, folder_markers = {}, []
    for obj in manifest["objects"]:
        rel = obj["key"][len(S3_PREFIX):]
        if obj["key"].endswith("/"):
            folder_markers.append(obj["key"])
        else:
            in_manifest[rel] = obj

    on_disk = {p.relative_to(RAW_DIR).as_posix(): p
               for p in RAW_DIR.rglob("*") if p.is_file()}
    expected = expected_paths()

    rows = []
    for rel in sorted(set(in_manifest) | set(on_disk) | expected):
        m = in_manifest.get(rel)
        local = on_disk.get(rel)
        size = local.stat().st_size if local else None
        digest = md5(local) if local else None
        rows.append({
            "path": rel,
            "expected": rel in expected,
            "in_manifest": m is not None,
            "on_disk": local is not None,
            "manifest_size": m["size"] if m else None,
            "disk_size": size,
            "size_match": (m["size"] == size) if (m and local) else None,
            "manifest_etag": m["etag"] if m else None,
            "disk_md5": digest,
            "md5_match": (m["etag"] == digest) if (m and local) else None,
            "last_modified": m["last_modified"] if m else None,
        })

    with open(OUT / "inventory.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    # Folder-level view of wearable_events/.
    wearable = RAW_DIR / "wearable_events"
    folders = sorted(p.name for p in wearable.iterdir() if p.is_dir()) if wearable.exists() else []

    def paths(pred):
        return [r["path"] for r in rows if pred(r)]

    summary = {
        "manifest_path": str(MANIFEST_PATH.relative_to(MANIFEST_PATH.parents[1])),
        "manifest_sha256": manifest_hash,
        "manifest_source": manifest["source"],
        "manifest_generated_at_utc": manifest["generated_at_utc"],
        "manifest_objects": len(manifest["objects"]),
        "manifest_folder_markers": folder_markers,
        "manifest_files": len(in_manifest),
        "disk_files": len(on_disk),
        "expected_files": len(expected),
        "in_manifest_not_on_disk": paths(lambda r: r["in_manifest"] and not r["on_disk"]),
        "on_disk_not_in_manifest": paths(lambda r: r["on_disk"] and not r["in_manifest"]),
        "size_mismatch": paths(lambda r: r["size_match"] is False),
        "md5_mismatch": paths(lambda r: r["md5_match"] is False),
        "expected_missing": paths(lambda r: r["expected"] and not r["on_disk"]),
        "unexpected_present": paths(lambda r: r["on_disk"] and not r["expected"]),
        "participant_folders_found": len(folders),
        "participant_folders_missing": sorted(set(PARTICIPANT_IDS) - set(folders)),
        "participant_folders_unexpected": sorted(set(folders) - set(PARTICIPANT_IDS)),
        "bytes_on_disk": sum(r["disk_size"] or 0 for r in rows),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    for k, v in summary.items():
        if isinstance(v, list):
            print(f"{k}: {len(v)}" + (f"  e.g. {v[:10]}" if v else ""))
        else:
            print(f"{k}: {v}")

    snapshot_ok = not any(summary[k] for k in (
        "in_manifest_not_on_disk", "on_disk_not_in_manifest", "size_mismatch", "md5_mismatch"))
    if not snapshot_ok:
        print("STOP: files on disk do not match the manifest.", file=sys.stderr)
        return 1
    print("Snapshot matches manifest.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
