"""Audit a generated report against its source CSVs without using the report builder."""

import argparse
import csv
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

REPORT_DATA = re.compile(
    r'<script id="report-data" type="application/json">(.*?)</script>',
    re.DOTALL,
)


class AuditMismatch(ValueError):
    """A report value differs from its independently calculated value."""


def read_exports(data_dir):
    exports = []
    for name in ("airlock-requests", "airlock-files", "producer-methods"):
        with (data_dir / f"{name}.csv").open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            exports.append(list(csv.DictReader(stream)))
    return exports


def compare(actual, expected, path):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key, value in expected.items():
            if key not in actual:
                raise AuditMismatch(f"{path}.{key}: field is absent")
            compare(actual[key], value, f"{path}.{key}")
        return
    if isinstance(expected, list) and isinstance(actual, list):
        compare(len(actual), len(expected), f"{path}.length")
        for index, (found, wanted) in enumerate(zip(actual, expected, strict=True)):
            compare(found, wanted, f"{path}[{index}]")
        return
    if (
        isinstance(actual, (int, float))
        and not isinstance(actual, bool)
        and isinstance(expected, float)
        and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12)
    ):
        return
    if isinstance(expected, int) and type(actual) is not int:
        raise AuditMismatch(f"{path}: expected integer {expected}, found {actual!r}")
    if actual != expected or isinstance(actual, bool) != isinstance(expected, bool):
        raise AuditMismatch(f"{path}: expected {expected!r}, found {actual!r}")


def distribution(values):
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return dict.fromkeys(
            ("sd", "q1", "q3", "low", "high", "max", "median", "mean")
        ) | {
            "n": 0,
            "total": 0,
        }

    def percentile(fraction):
        index, weight = divmod((count - 1) * fraction, 1)
        lower = int(index)
        upper = min(lower + 1, count - 1)
        return (1 - weight) * ordered[lower] + weight * ordered[upper]

    total = (
        sum(ordered) if all(isinstance(n, int) for n in ordered) else math.fsum(ordered)
    )
    mean = total / count
    q1, q3 = percentile(0.25), percentile(0.75)
    padding = (q3 - q1) * 1.5
    within_fences = [
        value for value in ordered if q1 - padding <= value <= q3 + padding
    ]
    return {
        "n": count,
        "total": total,
        "mean": mean,
        "median": percentile(0.5),
        "sd": math.sqrt(math.fsum((value - mean) ** 2 for value in ordered) / count),
        "q1": q1,
        "q3": q3,
        "low": float(min(within_fences)),
        "high": float(max(within_fences)),
        "max": float(ordered[-1]),
    }


def size_band(size):
    if not size:
        return "0 bytes"
    for mib, label in ((100, ">100 MiB"), (10, "10–100 MiB"), (1, "1–10 MiB")):
        if size > mib * 2**20:
            return label
    return "≤1 MiB"


def file_detail(raw, jobs):
    job = jobs.get(raw["job_id"], {})
    producer = job.get("producer")
    method = ">".join((job["upstream"], producer)) if job.get("upstream") else producer
    project, workspace = job.get("project"), job.get("workspace")
    detail = {
        "job": raw["job_id"],
        "format": raw["format"],
        "size": int(raw["size_bytes"]),
        "method": method,
        "producer": producer,
        "involvement": job.get("involvement"),
        "status": job.get("status"),
        "project": project,
        "workspace": workspace,
    }
    detail["group_labels"] = {
        "Method": method,
        "Format": detail["format"],
        "Size": size_band(detail["size"]),
        "Project": project,
        "Workspace": f"{project} / {workspace}",
        "Producer status": detail["status"],
    }
    return detail


def request_detail(raw, files):
    inventory = int(raw["num_files"])
    size = sum(file["size"] for file in files)
    formats = {file["format"] for file in files}
    involvement = {
        topic
        for file in files
        for topic, evidence in (
            ("Dataset", ("Dataset only", "Both")),
            ("Measures", ("Measures only", "Both")),
        )
        if file["involvement"] in evidence
    }
    involvement_label = {
        0: "Neither",
        1: f"{next(iter(involvement), '')} only",
        2: "Both",
    }
    methods = Counter(file["method"] for file in files)
    producers = Counter(file["producer"] for file in files)

    def qualifying(counts, share, fallback):
        return next(
            (
                label
                for label, count in counts.items()
                if count * 100 >= share * len(files)
            ),
            fallback,
        )

    method_labels_by_share = {
        str(share): qualifying(methods, share, "mixed") for share in (80, 100)
    }
    if "unknown" in methods:
        method_labels_by_share = dict.fromkeys(method_labels_by_share, "mixed")
    tool_labels_by_share = {
        str(share): qualifying(producers, share, "Multiple tools")
        for share in (80, 100)
    }
    activity = defaultdict(dict)
    for key, value in raw.items():
        if "_minutes_" in key:
            role, variant = key.split("_minutes_", 1)
            activity[variant][role] = float(value)
    first = files[0]
    return {
        "id": raw["request_id"],
        "group_labels_with_share": {
            "Method": method_labels_by_share,
            "Output-producing tool": tool_labels_by_share,
        },
        "size": size,
        "inventory": inventory,
        "submissions": int(raw["num_submission_rounds"]),
        "outcome": raw["completion_status"],
        "delay": float(raw["hours_to_completion"])
        if raw["hours_to_completion"]
        else None,
        "activity": dict(activity),
        "files": files,
        "group_labels": {
            "Dataset / measures involvement": involvement_label[len(involvement)],
            "File count": next(
                label
                for limit, label in (
                    (0, "0 files"),
                    (1, "1 file"),
                    (5, "2–5 files"),
                    (20, "6–20 files"),
                    (math.inf, "21+ files"),
                )
                if inventory <= limit
            ),
            "Total size": size_band(size),
            "Format mix": next(iter(formats))
            if len(formats) == 1
            else "Multiple formats",
            "Project": first["project"],
            "Workspace": f"{first['project']} / {first['workspace']}",
            "Completion status": raw["completion_status"],
        },
    }


def partition(rows, labels):
    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        for dimension, label in labels(row).items():
            groups[dimension]["null" if label is None else label].append(row)
    return groups


def check_request_group(actual, rows, path):
    compare(actual["requests"], len(rows), f"{path}.requests")
    for variant, roles in rows[0]["activity"].items():
        for role in roles:
            values = [row["activity"][variant][role] for row in rows]
            compare(
                actual["activity"][variant][role],
                distribution(values),
                f"{path}.activity.{variant}.{role}",
            )
            for basis, field, scale in (("file", "inventory", 1), ("kb", "size", 1000)):
                rates = [
                    minutes * scale / row[field]
                    for row, minutes in zip(rows, values, strict=True)
                    if row[field] > 0
                ]
                compare(
                    actual["rates"][variant][basis][role],
                    distribution(rates),
                    f"{path}.rates.{variant}.{basis}.{role}",
                )


def check_file_group(actual, rows, path):
    compare(
        actual,
        {
            "files": len(rows),
            "requests": len({file["request_id"] for file in rows}),
            "sizes": distribution([file["size"] for file in rows]),
        },
        path,
    )


def audit_report(report, data_dir, *, samples=8, seed=0):
    if samples < 1:
        raise ValueError("sample size must be positive")
    block = REPORT_DATA.search(report.read_text(encoding="utf-8"))
    if block is None:
        raise AuditMismatch("report-data script is missing")
    payload = json.loads(block[1])
    request_data, file_data = payload["requests"], payload["files"]
    requests, files, jobs = read_exports(data_dir)
    if not requests or not files:
        raise AuditMismatch("the exports must contain requests and files to audit")
    jobs = {job["job_id"]: job for job in jobs}
    by_request = defaultdict(list)
    file_details = []
    for file in files:
        detail = file_detail(file, jobs)
        by_request[file["request_id"]].append(detail)
        file_details.append(detail | {"request_id": file["request_id"]})
    expected_requests = {
        request["request_id"]: request_detail(
            request, by_request[request["request_id"]]
        )
        for request in requests
    }
    found_requests = {row["id"]: row for row in request_data["details"]}
    compare(len(request_data["details"]), len(expected_requests), "details.length")
    compare(sorted(found_requests), sorted(expected_requests), "details.ids")
    compare(request_data["count"], len(requests), "requests.count")
    compare(
        file_data["count"],
        sum(len(row["files"]) for row in expected_requests.values()),
        "files.count",
    )
    rng = random.Random(seed)

    def sample(values):
        return rng.sample(sorted(values), min(samples, len(values)))

    request_ids = sample(expected_requests)
    for request_id in request_ids:
        compare(
            found_requests[request_id],
            expected_requests[request_id],
            f"details[{request_id!r}]",
        )

    def audit_groups(actual_groups, expected_groups, path, check_group):
        count = 0
        compare(sorted(actual_groups), sorted(expected_groups), f"{path}.dimensions")
        for dimension, groups in expected_groups.items():
            actual = actual_groups[dimension]
            group_path = f"{path}[{dimension!r}]"
            compare(sorted(actual), sorted(groups), f"{group_path}.labels")
            for label in sample(groups):
                count += 1
                check_group(actual[label], groups[label], f"{group_path}[{label!r}]")
        return count

    request_rows = expected_requests.values()
    request_groups = audit_groups(
        request_data["group_by_options"],
        partition(request_rows, lambda row: row["group_labels"]),
        "requests.group_by_options",
        check_request_group,
    )
    by_share = request_data["group_by_options_with_share"]
    share_options = ("Method", "Output-producing tool")
    compare(
        sorted(by_share), sorted(share_options), "requests.group_by_options_with_share"
    )
    for option in share_options:
        request_groups += audit_groups(
            by_share[option],
            partition(
                request_rows,
                lambda row, option=option: row["group_labels_with_share"][option],
            ),
            f"requests.group_by_options_with_share[{option!r}]",
            check_request_group,
        )
    file_groups = audit_groups(
        file_data["group_by_options"],
        partition(file_details, lambda row: row["group_labels"]),
        "files.group_by_options",
        check_file_group,
    )
    return len(request_ids), file_groups, request_groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument(
        "--samples",
        type=int,
        default=8,
        help="maximum per dimension and for individual requests",
    )
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    try:
        requests, file_groups, request_groups = audit_report(
            args.report, args.data_dir, samples=args.samples, seed=args.seed
        )
    except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
        parser.exit(1, f"Report audit failed: {exc}\n")
    print(
        f"Audit passed (seed {args.seed}): {requests} requests, "
        f"{request_groups} request groups, {file_groups} file groups."
    )


if __name__ == "__main__":
    main()
