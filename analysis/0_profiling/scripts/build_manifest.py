"""
Build the pinned-snapshot manifest from S3.

Purpose:  Record the object keys, sizes, ETags and last-modified dates of the
          S3 source prefix, so profiling can verify that data/raw/ is an exact
          copy of it. Run once, on purpose (`make manifest`); `make profile`
          never calls it, so a profiling run never depends on network access.
Inputs:   s3://<S3_BUCKET>/<S3_PREFIX> via `aws s3api list-objects-v2`
          (read-only; uses the caller's configured AWS credentials)
Outputs:  data/raw_manifest.json
Findings: none (00_inventory.py checks the files on disk against this manifest)
"""

import json
import subprocess
from datetime import datetime, timezone

from config import MANIFEST_PATH, S3_BUCKET, S3_PREFIX


def list_objects() -> list[dict]:
    """Return every object under the prefix, following pagination."""
    objects, token = [], None
    while True:
        cmd = ["aws", "s3api", "list-objects-v2", "--bucket", S3_BUCKET,
               "--prefix", S3_PREFIX, "--output", "json"]
        if token:
            cmd += ["--continuation-token", token]
        page = json.loads(subprocess.run(cmd, check=True, capture_output=True,
                                         text=True).stdout)
        objects += page.get("Contents", [])
        token = page.get("NextContinuationToken")
        if not token:
            return objects


def main() -> None:
    objects = list_objects()
    manifest = {
        "source": f"s3://{S3_BUCKET}/{S3_PREFIX}",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "object_count": len(objects),
        "objects": [
            {
                "key": o["Key"],
                "size": o["Size"],
                "etag": o["ETag"].strip('"'),
                "last_modified": o["LastModified"],
            }
            for o in sorted(objects, key=lambda o: o["Key"])
        ],
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {MANIFEST_PATH} ({len(objects)} objects)")


if __name__ == "__main__":
    main()
