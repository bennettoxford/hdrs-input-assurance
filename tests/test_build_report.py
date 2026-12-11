import csv
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import build_report
from scripts.audit_report import REPORT_DATA, AuditMismatch, audit_report


@pytest.mark.parametrize(
    ("stata", "unknown", "share", "expected"),
    [
        (40, 5, 80, "Stata"),
        (40, 5, 100, "Multiple tools"),
        (4, 1, 80, "Stata"),
        (3, 1, 80, "Multiple tools"),
        (0, 5, 80, "unknown"),
    ],
)
def test_unknown_producers_count_toward_total(stata, unknown, share, expected):
    files = [{"producer": "Stata"}] * stata + [{"producer": "unknown"}] * unknown

    assert build_report.producer_group(files, share) == expected


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["Both", "Neither"], "Both"),
        (["Dataset only", "Measures only"], "Both"),
        (["Dataset only", "Unknown / incomplete"], "Dataset only"),
        (["Measures only", "Neither"], "Measures only"),
        (["Neither"], "Neither"),
    ],
)
def test_involvement_group(values, expected):
    assert (
        build_report.involvement_group([{"involvement": v} for v in values]) == expected
    )


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 bytes"),
        (1, "≤1 MiB"),
        (1024**2, "≤1 MiB"),
        (1024**2 + 1, "1–10 MiB"),
        (10 * 1024**2, "1–10 MiB"),
        (10 * 1024**2 + 1, "10–100 MiB"),
        (100 * 1024**2, "10–100 MiB"),
        (100 * 1024**2 + 1, ">100 MiB"),
    ],
)
def test_size_group_boundaries(size, expected):
    assert build_report.size_group(size) == expected


def test_distribution_uses_inclusive_quartiles_and_observed_whiskers():
    assert build_report.distribution([100, 4, 3, None, 2, 1, 0, -100]) == {
        "sd": pytest.approx(53.4732433569),
        "q1": 0.5,
        "q3": 3.5,
        "low": 0,
        "high": 4,
        "max": 100,
        "n": 7,
        "total": 10,
        "median": 2,
        "mean": pytest.approx(10 / 7),
    }


@pytest.mark.parametrize(
    ("values", "n", "value"),
    [([], 0, None), ([None, None], 0, None), ([None, 0], 1, 0)],
)
def test_distribution_with_fewer_than_two_observations(values, n, value):
    assert build_report.distribution(values) == {
        "sd": value,
        "q1": value,
        "q3": value,
        "low": value,
        "high": value,
        "max": value,
        "n": n,
        "total": 0,
        "median": value,
        "mean": value,
    }


VARIANT = "5m_request_only"
OTHER_VARIANT = "15m_including_nearby_min_session_5m"
SCRIPT_TEXT = "</script><em>example</em>"


def write_csv(path, header, rows, *, encoding="utf-8"):
    with path.open("w", newline="", encoding=encoding) as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


@pytest.fixture
def report_exports(tmp_path, monkeypatch):
    monkeypatch.setattr(build_report, "DATA_DIR", tmp_path)
    for name in ("REQUESTS_FILE", "FILES_FILE", "METHODS_FILE"):
        monkeypatch.setattr(
            build_report, name, tmp_path / getattr(build_report, name).name
        )

    activity_columns = [
        f"{role}_minutes_{gap}m_{mode}{suffix}"
        for gap in (5, 10, 15)
        for mode in ("request_only", "including_nearby")
        for suffix in ("", "_min_session_5m")
        for role in ("researcher", "checker", "unclassified")
    ]
    requests = [
        ("dominant", 5, 2, "completed", 2.5, 10, 0, 15),
        ("unknown-jobs", 2, 1, "unresolved", 99, None, 4, None),
        ("zero-size", 1, 1, "completed", None, 5, None, None),
        ("medium-inventory", 6, 1, "completed", 4, 8, None, None),
        ("large-inventory", 21, 1, "unresolved", None, 21, None, None),
        (SCRIPT_TEXT, 1, 1, "completed", 1, 3, None, None),
    ]
    request_rows = []
    for *request, researcher, checker, nearby_researcher in requests:
        activity = {
            f"researcher_minutes_{VARIANT}": researcher or 0,
            f"checker_minutes_{VARIANT}": checker or 0,
            f"researcher_minutes_{OTHER_VARIANT}": nearby_researcher or 0,
        }
        request_rows.append(
            [*request, *(activity.get(column, 0) for column in activity_columns)]
        )
    write_csv(
        build_report.REQUESTS_FILE,
        (
            "request_id",
            "num_files",
            "num_submission_rounds",
            "completion_status",
            "hours_to_completion",
            *activity_columns,
        ),
        request_rows,
        encoding="utf-8-sig",
    )
    write_csv(
        build_report.FILES_FILE,
        ("request_id", "job_id", "size_bytes", "format"),
        [
            *([("dominant", "dataset-job", 1000, "csv")] * 4),
            ("dominant", "measures-job", 1000, "txt"),
            ("unknown-jobs", "unmatched-job", 1000, "csv"),
            ("unknown-jobs", "", 1000, "csv"),
            ("zero-size", "dataset-job", 0, "csv"),
            *([("medium-inventory", "dataset-job", 1000, "csv")] * 6),
            *([("large-inventory", "dataset-job", 2000, "csv")] * 21),
            (SCRIPT_TEXT, "dataset-job", 0, "csv"),
        ],
    )
    write_csv(
        build_report.METHODS_FILE,
        (
            "job_id",
            "producer",
            "upstream",
            "involvement",
            "project",
            "workspace",
            "status",
        ),
        [
            (
                "dataset-job",
                "R",
                "generate-dataset",
                "Dataset only",
                "Café",
                "Analysis",
                "succeeded",
            ),
            (
                "measures-job",
                "Python",
                "",
                "Measures only",
                "Study B",
                "Analysis",
                "failed",
            ),
        ],
    )
    return tmp_path


@pytest.fixture
def report_data(report_exports):
    return build_report.build_data()


def test_build_data_groups_requests_and_files(report_data):
    assert set(report_data) == {"requests", "files"}
    requests = report_data["requests"]
    files = report_data["files"]
    assert (requests["count"], files["count"]) == (6, 36)
    details = {row["id"]: row for row in requests["details"]}
    dominant = details["dominant"]
    assert dominant["group_labels_with_share"] == {
        "Method": {"80": "generate-dataset>R", "100": "mixed"},
        "Output-producing tool": {"80": "R", "100": "Multiple tools"},
    }
    assert dominant["group_labels"] == {
        "Dataset / measures involvement": "Both",
        "File count": "2–5 files",
        "Total size": "≤1 MiB",
        "Format mix": "Multiple formats",
        "Project": "Café",
        "Workspace": "Café / Analysis",
        "Completion status": "completed",
    }
    assert dominant["files"][0] == {
        "group_labels": {
            "Method": "generate-dataset>R",
            "Format": "csv",
            "Size": "≤1 MiB",
            "Project": "Café",
            "Workspace": "Café / Analysis",
            "Producer status": "succeeded",
        },
        "job": "dataset-job",
        "format": "csv",
        "size": 1000,
        "method": "generate-dataset>R",
        "producer": "R",
        "involvement": "Dataset only",
        "status": "succeeded",
        "project": "Café",
        "workspace": "Analysis",
    }
    unknown = details["unknown-jobs"]
    assert unknown["group_labels_with_share"] == {
        "Method": {"80": None, "100": None},
        "Output-producing tool": {"80": None, "100": None},
    }
    assert unknown["group_labels"]["Dataset / measures involvement"] == "Neither"
    assert unknown["group_labels"]["Project"] is None
    assert unknown["group_labels"]["Workspace"] == "None / None"
    assert unknown["files"][0]["involvement"] is None

    assert details["zero-size"]["group_labels"]["Total size"] == "0 bytes"
    assert details["medium-inventory"]["group_labels"]["File count"] == "6–20 files"
    assert details["large-inventory"]["group_labels"]["File count"] == "21+ files"
    assert details[SCRIPT_TEXT]["group_labels"]["File count"] == "1 file"

    by_share = requests["group_by_options_with_share"]
    assert set(by_share) == {"Method", "Output-producing tool"}
    assert by_share["Method"]["80"]["generate-dataset>R"]["requests"] == 5
    assert by_share["Method"]["100"]["generate-dataset>R"]["requests"] == 4
    assert by_share["Output-producing tool"]["80"]["R"]["requests"] == 5
    assert by_share["Output-producing tool"]["100"]["R"]["requests"] == 4
    groups = requests["group_by_options"]
    assert "Output-producing tool" not in groups
    assert groups["Workspace"]["Café / Analysis"]["requests"] == 5
    assert groups["Format mix"]["csv"]["requests"] == 5
    file_group = files["group_by_options"]["Method"]["generate-dataset>R"]
    assert (
        file_group["files"],
        file_group["requests"],
        file_group["sizes"]["total"],
    ) == (
        33,
        5,
        52000,
    )


def test_build_data_summarizes_activity_and_rates(report_data):
    projects = report_data["requests"]["group_by_options"]["Project"]
    cafe = projects["Café"]

    activity = cafe["activity"]
    assert activity[VARIANT]["researcher"]["total"] == 47
    assert activity[OTHER_VARIANT]["researcher"]["total"] == 15
    assert activity[VARIANT]["checker"]["n"] == 5
    assert activity[VARIANT]["unclassified"]["total"] == 0
    per_file = cafe["rates"][VARIANT]["file"]
    per_kb = cafe["rates"][VARIANT]["kb"]
    assert per_file["researcher"]["n"] == 5
    assert per_file["researcher"]["total"] == pytest.approx(37 / 3)
    assert per_kb["researcher"]["n"] == 3
    assert per_kb["researcher"]["total"] == pytest.approx(2 + 8 / 6 + 0.5)
    for rates, n in ((per_file, 5), (per_kb, 3)):
        assert (
            rates["checker"]["n"],
            rates["checker"]["low"],
            rates["checker"]["high"],
            rates["checker"]["max"],
        ) == (n, 0, 0, 0)
        assert rates["unclassified"]["total"] == 0
    assert projects[None]["rates"][VARIANT]["file"]["checker"]["median"] == 2


def test_build_data_rejects_stale_producer_export(report_exports):
    write_csv(build_report.METHODS_FILE, ("job_id", "producer"), [("job", "R")])
    with pytest.raises(ValueError, match="just classify"):
        build_report.build_data()


@pytest.mark.parametrize("custom_output", [False, True])
def test_main_embeds_report_json(report_exports, monkeypatch, capsys, custom_output):
    output = report_exports / ("custom.html" if custom_output else "report.html")
    arguments = (
        ["build_report.py", "--output", str(output)]
        if custom_output
        else ["build_report.py"]
    )
    monkeypatch.setattr(sys, "argv", arguments)

    build_report.main()

    html = output.read_text(encoding="utf-8")
    payload = html.split('<script id="report-data" type="application/json">', 1)[
        1
    ].split("</script>", 1)[0]
    assert "__REPORT_DATA__" not in html
    assert SCRIPT_TEXT not in html
    # JSON object keys are strings, so unclassified cohort keys become "null".
    expected = json.loads(json.dumps(build_report.build_data()))
    assert json.loads(payload) == expected
    assert capsys.readouterr().out == f"Wrote {output}\n"


@pytest.fixture
def generated_report(report_exports, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["build_report.py"])
    build_report.main()
    return report_exports / "report.html"


def test_independent_audit(generated_report):
    requests, file_groups, request_groups = audit_report(
        generated_report, generated_report.parent, samples=3, seed=41
    )
    assert requests == 3
    assert file_groups > 6
    assert request_groups > 12


@pytest.mark.parametrize(
    ("path", "message"),
    [
        (("requests", "details", 0, "inventory"), r"details\['dominant'\]\.inventory"),
        (
            ("files", "group_by_options", "Format", "csv", "sizes", "median"),
            r"sizes\.median",
        ),
        (
            (
                "requests",
                "group_by_options_with_share",
                "Method",
                "80",
                "generate-dataset>R",
                "rates",
                VARIANT,
                "kb",
                "researcher",
                "mean",
            ),
            r"rates.*researcher\.mean",
        ),
        (
            (
                "requests",
                "group_by_options",
                "Project",
                "Café",
                "activity",
                VARIANT,
                "researcher",
                "total",
            ),
            r"activity.*researcher\.total",
        ),
    ],
)
def test_independent_audit_detects_changed_metrics(generated_report, path, message):
    report = generated_report.read_text(encoding="utf-8")
    block = REPORT_DATA.search(report)
    payload = json.loads(block[1])
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] += 1
    start, end = block.span(1)
    altered = json.dumps(payload).replace("<", "\\u003c")
    generated_report.write_text(
        report[:start] + altered + report[end:], encoding="utf-8"
    )
    with pytest.raises(AuditMismatch, match=message):
        audit_report(generated_report, generated_report.parent)


@pytest.mark.browser
@pytest.mark.skipif(
    not os.getenv("REPORT_BROWSER"), reason="run with just test-report-browser"
)
@pytest.mark.parametrize(
    "scenario", ["activity", "requests", "scatter", "files", "saved_view"]
)
def test_generated_report_in_chromium(generated_report, tmp_path, scenario):
    chrome = os.getenv("REPORT_CHROME") or next(
        (
            path
            for name in ("google-chrome", "chromium", "chromium-browser")
            if (path := shutil.which(name))
        ),
        None,
    )
    if chrome is None:
        pytest.fail(
            "Install Chrome or Chromium, or point REPORT_CHROME at its executable"
        )

    listener = """<script>
      window.reportBrowserErrors = [];
      window.addEventListener('error', (event) => {
        window.reportBrowserErrors.push(event.message || 'Failed to load a report resource');
      }, true);
      window.addEventListener('unhandledrejection', (event) => {
        window.reportBrowserErrors.push(String(event.reason));
      });
    </script>"""
    scenarios = (
        Path(__file__).with_name("report_browser.js").read_text(encoding="utf-8")
    )
    report = generated_report.read_text(encoding="utf-8")
    start = REPORT_DATA.search(report).start()
    report = report[:start] + listener + report[start:]
    selection = f"window.reportBrowserScenario = {json.dumps(scenario)};"
    report = report.replace(
        "</html>", f"<script>{selection}\n{scenarios}</script>\n</html>", 1
    )
    generated_report.write_text(report, encoding="utf-8")
    process = subprocess.run(
        [
            chrome,
            "--headless",
            "--no-first-run",
            "--disable-background-networking",
            "--window-size=1440,1000",
            f"--user-data-dir={tmp_path / 'chrome-profile'}",
            "--dump-dom",
            generated_report.as_uri(),
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=45,
    )
    assert process.returncode == 0, process.stderr
    result = re.search(
        r'<pre id="report-browser-result" data-status="(\w+)">(.*?)</pre>',
        process.stdout,
        re.DOTALL,
    )
    assert result is not None, f"Browser test script did not finish\n{process.stderr}"
    assert result[1] == "passed", html.unescape(result[2])
