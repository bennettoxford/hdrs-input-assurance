"""Build a self-contained restricted analysis HTML report from local CSV exports."""

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
REQUESTS_FILE = DATA_DIR / "airlock-requests.csv"
FILES_FILE = DATA_DIR / "airlock-files.csv"
METHODS_FILE = DATA_DIR / "producer-methods.csv"
ROLES = ("researcher", "checker", "unclassified")
SHARES = (80, 100)
GROUP_BY_OPTIONS_WITH_SHARE = ("Method", "Output-producing tool")
VARIANTS = tuple(
    f"{gap}m_{mode}{suffix}"
    for gap in (5, 10, 15)
    for mode in ("request_only", "including_nearby")
    for suffix in ("", "_min_session_5m")
)


def producer_group(files, share):
    """Classify a request based on the producing tool of its files.
    If a single tool produced at least `share`% of the files, return that tool's name.
    Otherwise return "Multiple tools".
    """
    counts = Counter(file["producer"] for file in files)
    producer, n = counts.most_common(1)[0]
    if n * 100 >= len(files) * share:
        return producer
    return "Multiple tools"


def involvement_group(files):
    """Each file is already classified as "Dataset only", "Measures only", "Both" or "Neither".
    This function classifies a request based on all the files it contains."""
    values = {file["involvement"] for file in files}
    if "Both" in values:
        return "Both"
    if "Dataset only" in values and "Measures only" in values:
        return "Both"
    if "Dataset only" in values:
        return "Dataset only"
    if "Measures only" in values:
        return "Measures only"
    return "Neither"


def read_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def distribution(values):
    present = sorted(value for value in values if value is not None)
    quartiles = (
        statistics.quantiles(present, n=4, method="inclusive") if present else None
    )
    q1, q3 = (quartiles[0], quartiles[2]) if present else (None, None)
    iqr = q3 - q1 if present else None
    return {
        "sd": statistics.pstdev(present) if present else None,
        "q1": q1,
        "q3": q3,
        "low": next((v for v in present if v >= q1 - 1.5 * iqr), None),
        "high": next((v for v in reversed(present) if v <= q3 + 1.5 * iqr), None),
        "max": present[-1] if present else None,
        "n": len(present),
        "total": sum(present),
        "median": statistics.median(present) if present else None,
        "mean": statistics.mean(present) if present else None,
    }


def size_group(size):
    """Classify file size into buckets"""
    if size == 0:
        return "0 bytes"
    for limit, label in (
        (1048576, "≤1 MiB"),
        (10485760, "1–10 MiB"),
        (104857600, "10–100 MiB"),
    ):
        if size <= limit:
            return label
    return ">100 MiB"


def file_summary(rows):
    return {
        "files": len(rows),
        "requests": len({row["request_id"] for row in rows}),
        "sizes": distribution([row["size"] for row in rows]),
    }


def group_summaries(rows, dimensions, label, summarize):
    summaries = {}
    for dimension in dimensions:
        groups = defaultdict(list)
        for row in rows:
            groups[label(row, dimension)].append(row)
        summaries[dimension] = {
            label: summarize(group) for label, group in groups.items()
        }
    return summaries


def request_summary(rows):
    return {
        "rates": {
            variant: {
                basis: {
                    role: distribution(
                        [
                            row["activity"][variant][role] / (row[field] / scale)
                            if row["activity"][variant][role] is not None
                            and row[field] is not None
                            and row[field] > 0
                            else None
                            for row in rows
                        ]
                    )
                    for role in ROLES
                }
                for basis, field, scale in (
                    ("file", "inventory", 1),
                    ("kb", "total_size", 1000),
                )
            }
            for variant in VARIANTS
        },
        "requests": len(rows),
        "files": sum(row["file_rows"] for row in rows),
        "activity": {
            variant: {
                role: distribution([row["activity"][variant][role] for row in rows])
                for role in ROLES
            }
            for variant in VARIANTS
        },
    }


def build_data():
    jobs = {row["job_id"]: row for row in read_csv(METHODS_FILE)}
    if jobs and "upstream" not in next(iter(jobs.values())):
        raise ValueError("Run 'just classify' to refresh the producer-methods CSV.")
    requests = {row["request_id"]: row for row in read_csv(REQUESTS_FILE)}
    files = read_csv(FILES_FILE)
    by_request = defaultdict(list)
    for row in files:
        job_id = row["job_id"]
        job = jobs.get(job_id, {})
        row["project"] = job.get("project")
        row["workspace"] = job.get("workspace")
        row["size"] = int(row["size_bytes"])
        producer = job.get("producer")
        upstream = job.get("upstream")
        row["workflow"] = f"{upstream}>{producer}" if upstream else producer
        row["producer"] = producer
        row["involvement"] = job.get("involvement")
        row["status"] = job.get("status")
        by_request[row["request_id"]].append(row)
        row["group_labels"] = {
            "Method": row["workflow"],
            "Format": row["format"],
            "Size": size_group(row["size"]),
            "Project": row["project"],
            "Workspace": f"{row['project']} / {row['workspace']}",
            "Producer status": row["status"],
        }
    for rid, row in requests.items():
        request_files = by_request[rid]
        count = int(row["num_files"])
        row["inventory"] = count
        row["file_rows"] = len(request_files)
        row["submissions"] = int(row["num_submission_rounds"])
        row["delay"] = (
            float(row["hours_to_completion"]) if row["hours_to_completion"] else None
        )
        row["activity"] = {
            variant: {role: float(row[f"{role}_minutes_{variant}"]) for role in ROLES}
            for variant in VARIANTS
        }
        counts = Counter(f["workflow"] for f in request_files)
        complete = bool(request_files) and count is not None and "unknown" not in counts
        dominant, n = counts.most_common(1)[0] if counts else (None, 0)
        row["group_labels_with_share"] = {
            "Method": {
                str(share): dominant
                if complete and n * 100 >= len(request_files) * share
                else "mixed"
                for share in SHARES
            },
            "Output-producing tool": {
                str(share): producer_group(request_files, share) for share in SHARES
            },
        }
        row["total_size"] = (
            sum(f["size"] for f in request_files)
            if count is not None and all(f["size"] is not None for f in request_files)
            else None
        )
        formats = {f["format"] for f in request_files}
        row["group_labels"] = {
            "Dataset / measures involvement": involvement_group(request_files),
            "File count": "0 files"
            if count == 0
            else "1 file"
            if count == 1
            else "2–5 files"
            if count <= 5
            else "6–20 files"
            if count <= 20
            else "21+ files",
            "Total size": size_group(row["total_size"]),
            "Format mix": next(iter(formats))
            if len(formats) == 1
            else "Multiple formats"
            if request_files
            else "No files",
            "Project": request_files[0]["project"],
            "Workspace": f"{request_files[0]['project']} / {request_files[0]['workspace']}",
            "Completion status": row["completion_status"],
        }
    rows = list(requests.values())
    request_groups = group_summaries(
        rows,
        (
            "Dataset / measures involvement",
            "File count",
            "Total size",
            "Format mix",
            "Project",
            "Workspace",
            "Completion status",
        ),
        lambda row, option: row["group_labels"][option],
        request_summary,
    )
    request_groups_with_share = {
        option: group_summaries(
            rows,
            tuple(str(share) for share in SHARES),
            lambda row, share, option=option: row["group_labels_with_share"][option][
                share
            ],
            request_summary,
        )
        for option in GROUP_BY_OPTIONS_WITH_SHARE
    }
    details = [
        {
            "id": r["request_id"],
            "group_labels": r["group_labels"],
            "group_labels_with_share": r["group_labels_with_share"],
            "size": r["total_size"],
            "inventory": r["inventory"],
            "submissions": r["submissions"],
            "outcome": r["completion_status"],
            "delay": r["delay"],
            "activity": r["activity"],
            "files": [
                {
                    "group_labels": f["group_labels"],
                    "job": f["job_id"],
                    "format": f["format"],
                    "size": f["size"],
                    "method": f["workflow"],
                    "producer": f["producer"],
                    "involvement": f["involvement"],
                    "status": f["status"],
                    "project": f["project"],
                    "workspace": f["workspace"],
                }
                for f in by_request[r["request_id"]]
            ],
        }
        for r in rows
    ]
    return {
        "requests": {
            "count": len(rows),
            "details": details,
            "group_by_options": request_groups,
            "group_by_options_with_share": request_groups_with_share,
        },
        "files": {
            "count": sum(row["file_rows"] for row in rows),
            "group_by_options": group_summaries(
                files,
                ("Method", "Format", "Size", "Project", "Workspace", "Producer status"),
                lambda row, option: row["group_labels"][option],
                file_summary,
            ),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DATA_DIR / "report.html")
    args = parser.parse_args()
    data = build_data()
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    template = (ROOT / "report_template.html").read_text(encoding="utf-8")
    html = template.replace("__REPORT_DATA__", payload)
    args.output.write_text(html, encoding="utf-8")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
