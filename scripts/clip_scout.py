"""Local scene-index and review-candidate generator; does not infer virality or truth."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
import json
import math
from pathlib import Path
import re
import subprocess

from job_controller import media_receipt, nonempty
from media_worker import probe, validate_range

MAX_CANDIDATES = 100
MAX_WINDOWS = 10000


def candidate_windows(duration, cuts, minimum=15, maximum=40, top=8):
    if not all(math.isfinite(x) for x in (duration, minimum, maximum)):
        raise ValueError("durations must be finite")
    if not (duration > 0 and 0.1 <= minimum <= maximum and isinstance(top, int) and 1 <= top <= MAX_CANDIDATES):
        raise ValueError("require positive duration, 0.1 <= minimum <= maximum, 1 <= top <= 100")
    cuts = sorted({float(t) for t in cuts if math.isfinite(t) and 0 < t < duration})
    length = min(maximum, duration)
    latest = max(0.0, duration - length)
    stride = max(minimum / 2, latest / MAX_WINDOWS)
    anchors = [min(latest, n * stride) for n in range(math.ceil(latest / stride) + 1)]
    # Add scene-aligned starts (subsample on very long inputs to cap memory).
    step = max(1, math.ceil(len(cuts) / MAX_WINDOWS))
    anchors += [max(0.0, min(latest, cut)) for cut in cuts[::step]]
    anchors += [0.0, latest]
    unique = sorted(set(anchors))
    rows = []
    for start in unique:
        end = min(duration, start + length)
        if end <= start:
            continue
        count = bisect_left(cuts, end) - bisect_right(cuts, start)
        rows.append({"start": start, "end": end, "scene_cuts": count})
    # Avoid flooding the slate with almost identical windows. The count
    # indicates motion/edit opportunities, not editorial value.
    rows.sort(key=lambda w: (-w["scene_cuts"], w["start"]))
    picked = []
    for row in rows:
        if any(max(0, min(row["end"], other["end"]) - max(row["start"], other["start"])) >
               (row["end"] - row["start"]) * .75 for other in picked):
            continue
        picked.append({**row, "id": f"candidate-{len(picked)+1:03d}", "review_required": True})
        if len(picked) >= top:
            break
    return picked


def analyze(source, rights, provenance, minimum=15, maximum=40, top=8, threshold=.35):
    if not nonempty(rights) or not nonempty(provenance):
        raise ValueError("rights and provenance assertions required")
    if not math.isfinite(threshold) or not 0 < threshold < 1:
        raise ValueError("scene threshold must be between 0 and 1")
    receipt = media_receipt(source)
    path = receipt["path"]
    info = probe(path)
    videos = [st for st in info["streams"] if st["codec_type"] == "video" and not st.get("disposition", {}).get("attached_pic")]
    if not videos:
        raise ValueError("source needs a playable video stream")
    # The renderer uses the first video stream. Reject artwork-first files instead
    # of silently indexing a different stream from the one that would be rendered.
    if videos[0]["index"] != next(st["index"] for st in info["streams"] if st["codec_type"] == "video"):
        raise ValueError("first video stream is attached artwork")
    total = float(info["format"]["duration"])
    if videos[0].get("duration") not in (None, "N/A"):
        total = min(total, float(videos[0]["duration"]))
    candidate_windows(total, [], minimum, maximum, top)
    # No frame exports, no overwritten projects, no external acquisition.
    # Return code must be successful; no silent empty results on decoder errors.
    proc = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "info", "-xerror",
                           "-i", path, "-map", "0:v:0", "-an", "-vf",
                           f"setpts=PTS-STARTPTS,select='gt(scene,{threshold})',showinfo",
                           "-f", "null", "-"], check=True, capture_output=True, text=True)
    cuts = sorted({float(m) for m in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", proc.stderr)
                   if 0 < float(m) < total})
    if media_receipt(path) != receipt:
        raise ValueError("source changed during analysis")
    return {"schema": "ssgreaper-clip-scout-v1", "source": receipt, "rights": rights,
            "provenance": provenance, "duration_seconds": total, "scene_threshold": threshold,
            "scene_boundary_seconds": cuts, "candidates": candidate_windows(total, cuts, minimum, maximum, top),
            "editorial_review": "required",
            "limitations": "Visual cut heuristic only; not a transcript, factual finding, or virality forecast."}


def build_manifest(report, picks):
    if report.get("schema") != "ssgreaper-clip-scout-v1" or not picks or len(set(picks)) != len(picks):
        raise ValueError("require a scout report and unique explicit candidate selections")
    receipt = report["source"]
    if media_receipt(receipt["path"]) != receipt:
        raise ValueError("source changed since analysis")
    if not nonempty(report.get("rights")) or not nonempty(report.get("provenance")):
        raise ValueError("rights and provenance assertions required")
    by_id = {row["id"]: row for row in report["candidates"]}
    segments = []
    for pick in picks:
        if pick not in by_id:
            raise ValueError(f"unknown candidate: {pick}")
        row = by_id[pick]
        start, end = float(row["start"]), float(row["end"])
        validate_range(receipt["path"], start, end)
        if end > report["duration_seconds"]:
            raise ValueError("selected range exceeds analyzed video")
        segments.append({"source": receipt["path"], "start": start, "end": end,
                         "rights": report["rights"], "provenance": report["provenance"],
                         "expected_sha256": receipt["sha256"]})
    return {"segments": segments, "editorial_review": "required"}


def write_new(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, indent=2)
        out.write("\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze")
    a.add_argument("source")
    a.add_argument("report")
    a.add_argument("--rights", required=True)
    a.add_argument("--provenance", required=True)
    a.add_argument("--minimum", type=float, default=15)
    a.add_argument("--maximum", type=float, default=40)
    a.add_argument("--top", type=int, default=8)
    a.add_argument("--threshold", type=float, default=.35)
    m = sub.add_parser("manifest")
    m.add_argument("report")
    m.add_argument("output")
    m.add_argument("--pick", action="append", required=True)
    args = p.parse_args()
    try:
        if args.command == "analyze":
            data = analyze(args.source, args.rights, args.provenance, args.minimum, args.maximum, args.top, args.threshold)
            write_new(args.report, data)
        else:
            data = build_manifest(json.loads(Path(args.report).read_text(encoding="utf-8")), args.pick)
            write_new(args.output, data)
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
