"""Tests for scripts/classify_jobs.py using invented commands, definitions and CSV inputs."""

import csv
import json

import pytest
import yaml

from scripts import classify_jobs
from scripts.classify_jobs import (
    classifier,
    creation_method,
    job_ids_from_airlock,
    job_metadata,
    job_methods,
    requests,
    workflow_involvement,
)


class FakeCursor:
    """Stands in for a psycopg cursor: supports execute/fetchall/iteration."""

    def __init__(self, rows):
        self.rows = rows
        self.executed = None
        self.params = None

    def execute(self, query, params=None):
        self.executed = query
        self.params = params

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FakeConnection:
    def __init__(self, cursor):
        self.read_only = None
        self._cursor = cursor

    def cursor(self, name=None):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FakeConnect:
    """Stands in for psycopg.connect: records the URL(s) it was called with."""

    def __init__(self, rows):
        self.cursor = FakeCursor(rows)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return FakeConnection(self.cursor)


# -- workflow_involvement ----------------------------------------------------


@pytest.mark.parametrize(
    ("methods", "expected"),
    [
        ({"generate-dataset", "r"}, "Dataset only"),
        ({"generate-measures", "python"}, "Measures only"),
        ({"generate-dataset", "generate-measures", "r"}, "Both"),
        ({"sqlrunner", "python"}, "Neither"),
        ({"generate-dataset-helper"}, "Neither"),
    ],
)
def test_workflow_involvement(methods, expected):
    assert workflow_involvement(methods) == expected


# -- creation_method ----------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("python:latest analysis.py --label generate-measures", "python"),
        ("r:latest analysis.R python", "r"),
        ("sqlrunner-helper invented.sql", "sqlrunner-helper"),
        ("sqlrunner:latest invented.sql", "sqlrunner"),
        ("sql-runner invented.sql", "sql-runner"),
        ("ehrql:latest generate-dataset invented.py", "generate-dataset"),
        ("ehrql generate-measures invented.py", "generate-measures"),
        ("stata-mp:latest analysis.do python", "stata-mp"),
    ],
)
def test_creation_method_returns_lowercased_executable(command, expected):
    """No normalisation happens: the executable is used verbatim, lowercased."""
    assert creation_method(command) == expected


@pytest.mark.parametrize(
    ("command", "exception"),
    [
        ("ehrql dump-dataset --label generate-measures", AssertionError),
        ("python 'broken", ValueError),
        ("   ", IndexError),
        ("", IndexError),
    ],
)
def test_creation_method_raises_for_malformed_commands(command, exception):
    """Malformed or unrecognised commands raise rather than degrading to 'unknown'."""
    with pytest.raises(exception):
        creation_method(command)


# -- classifier ---------------------------------------------------------------


@pytest.fixture
def definition():
    return json.dumps(
        {
            "actions": {
                "dataset": {"run": "ehrql generate-dataset invented.py"},
                "measures": {"run": "ehrql generate-measures invented.py"},
                "r": {"run": "r:latest analysis.R", "needs": ["measures"]},
                "r_again": {"run": "r:latest more.R", "needs": ["r"]},
                "stata": {"run": "stata-mp:latest analysis.do", "needs": ["dataset"]},
                "both": {"run": "r:latest both.R", "needs": ["dataset", "measures"]},
                "neither": {"run": "python:latest analysis.py"},
                "python_again": {
                    "run": "python:latest more.py",
                    "needs": ["neither"],
                },
                "chained": {
                    "run": "python:latest chained.py",
                    "needs": ["stata", "r"],
                },
                "incomplete": {"run": "r:latest analysis.R", "needs": ["missing"]},
                "empty_command": {"run": ""},
                "broken": {"run": "r:latest analysis.R", "needs": "dataset"},
            }
        }
    )


@pytest.mark.parametrize(
    ("action", "command", "expected"),
    [
        (
            "dataset",
            "ehrql generate-dataset invented.py",
            ("generate-dataset", "", "Dataset only"),
        ),
        (
            "measures",
            "ehrql generate-measures invented.py",
            ("generate-measures", "", "Measures only"),
        ),
        ("r", "r:latest analysis.R", ("R", "generate-measures", "Measures only")),
        # Ancestry is transitive: a grandchild still sees the original producer.
        ("r_again", "r:latest more.R", ("R", "generate-measures", "Measures only")),
        (
            "stata",
            "stata-mp:latest analysis.do",
            ("Stata", "generate-dataset", "Dataset only"),
        ),
        (
            "both",
            "r:latest both.R",
            ("R", "generate-dataset+generate-measures", "Both"),
        ),
        ("neither", "python:latest analysis.py", ("Python", "", "Neither")),
        ("python_again", "python:latest more.py", ("Python", "", "Neither")),
        (
            "chained",
            "python:latest chained.py",
            ("Python", "R+Stata+generate-dataset+generate-measures", "Both"),
        ),
    ],
)
def test_classifier_declared_ancestry(definition, action, command, expected):
    classify = classifier(definition)
    assert classify(action, command) == expected


def test_classifier_follows_executed_command_not_stored_run(definition):
    """The immediate producer comes from the executed command, not the declared run line."""
    classify = classifier(definition)
    assert classify("r", "stata-mp:latest actual.do") == (
        "Stata",
        "generate-measures",
        "Measures only",
    )


def test_classifier_is_memoised_per_definition(definition):
    """Repeated calls with the same definition string reuse the same classify closure."""
    assert classifier(definition) is classifier(definition)


def test_classifier_raises_for_missing_dependency(definition):
    classify = classifier(definition)
    with pytest.raises(KeyError):
        classify("incomplete", "r:latest analysis.R")


def test_classifier_raises_for_non_list_needs(definition):
    """A 'needs' value that isn't a list isn't validated at the top level and is
    iterated character-by-character, so each "dependency" is a single letter that
    can't be a real action name."""
    classify = classifier(definition)
    with pytest.raises(KeyError):
        classify("broken", "r:latest analysis.R")


def test_classifier_raises_for_empty_command(definition):
    classify = classifier(definition)
    with pytest.raises(IndexError):
        classify("empty_command", "")


def test_classifier_raises_for_unknown_action(definition):
    classify = classifier(definition)
    with pytest.raises(KeyError):
        classify("missing-action", "python:latest x.py")


def test_classifier_malformed_yaml_raises_error():
    with pytest.raises(yaml.YAMLError):
        classifier(
            "actions:\n  - run: python:latest x.py\n  - needs: [dataset, measures"
        )


# -- job_ids_from_airlock --------------------------------------------------------


def test_job_ids_from_airlock_reads_csv_and_skips_blanks(tmp_path, monkeypatch):
    files = tmp_path / "files.csv"
    files.write_text(
        "job_id,other\njob-1,x\n,y\njob-2,z\n",
        encoding="utf-8-sig",
    )
    monkeypatch.setattr(classify_jobs, "AIRLOCK_FILES", files)
    assert job_ids_from_airlock() == {"job-1", "job-2"}


# -- job_methods ------------------------------------------------------------------


def test_job_methods_classifies_only_wanted_jobs(monkeypatch, definition):
    other_definition = json.dumps(
        {"actions": {"irrelevant": {"run": "python 'broken"}}}
    )
    fake_requests = [
        (
            definition,
            [
                ["job-1", "r", "r:latest analysis.R"],
                ["job-unwanted", "neither", "python:latest analysis.py"],
            ],
        ),
        (other_definition, [["job-also-unwanted", "irrelevant", "python 'broken"]]),
    ]
    monkeypatch.setattr(classify_jobs, "requests", lambda: iter(fake_requests))
    methods = job_methods({"job-1"})
    assert methods == {"job-1": ("R", "generate-measures", "Measures only")}


def test_job_methods_raises_on_duplicate_job_id(monkeypatch, definition):
    fake_requests = [
        (definition, [["job-1", "neither", "python:latest analysis.py"]]),
        (definition, [["job-1", "neither", "python:latest analysis.py"]]),
    ]
    monkeypatch.setattr(classify_jobs, "requests", lambda: iter(fake_requests))
    with pytest.raises(ValueError, match="Duplicate job"):
        job_methods({"job-1"})


# -- requests -----------------------------------------------------------------------


def test_requests_streams_rows_from_a_named_cursor(monkeypatch):
    rows = [("def-1", [["job-1", "action-1", "command-1"]])]
    fake_connect = FakeConnect(rows)
    monkeypatch.setattr(classify_jobs.psycopg, "connect", fake_connect)
    assert list(requests()) == rows
    assert fake_connect.urls == [classify_jobs.DATABASE_URL]
    assert "jobserver_job" in fake_connect.cursor.executed
    assert "j.status" not in fake_connect.cursor.executed


# -- job_metadata -------------------------------------------------------------------


def test_job_metadata_queries_and_formats_rows(monkeypatch):
    rows = [
        ("job-1", "project-1", "workspace-1", "Failed"),
        ("job-2", "project-2", "workspace-2", "0"),
    ]
    fake_connect = FakeConnect(rows)
    monkeypatch.setattr(classify_jobs.psycopg, "connect", fake_connect)
    result = job_metadata({"job-1", "job-2"})
    assert result == {
        "job-1": ("project-1", "workspace-1", "failed"),
        "job-2": ("project-2", "workspace-2", "succeeded"),
    }
    assert fake_connect.cursor.params == (["job-1", "job-2"],)


# -- export_job_methods ---------------------------------------------------------------


def test_export_job_methods_writes_union_of_methods_and_metadata(tmp_path, monkeypatch):
    airlock_files = tmp_path / "files.csv"
    airlock_files.write_text(
        "job_id\njob-with-both\njob-methods-only\njob-workspace-only\n",
        encoding="utf-8-sig",
    )
    output = tmp_path / "producer-methods.csv"
    monkeypatch.setattr(classify_jobs, "AIRLOCK_FILES", airlock_files)
    monkeypatch.setattr(classify_jobs, "OUTPUT", output)
    monkeypatch.setattr(
        classify_jobs,
        "job_methods",
        lambda job_ids: {
            "job-with-both": ("Python", "R+sqlrunner", "Neither"),
            "job-methods-only": ("generate-dataset", "", "Dataset only"),
        },
    )
    monkeypatch.setattr(
        classify_jobs,
        "job_metadata",
        lambda job_ids: {
            "job-with-both": ("project-1", "workspace-1", "succeeded"),
            "job-workspace-only": ("project-2", "workspace-2", "failed"),
        },
    )

    classify_jobs.export_job_methods()

    with output.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == [
            "job_id",
            "producer",
            "upstream",
            "involvement",
            "project",
            "workspace",
            "status",
        ]
        rows = list(reader)
    assert rows == [
        {
            "job_id": "job-methods-only",
            "producer": "generate-dataset",
            "upstream": "",
            "involvement": "Dataset only",
            "project": "",
            "workspace": "",
            "status": "",
        },
        {
            "job_id": "job-with-both",
            "producer": "Python",
            "upstream": "R+sqlrunner",
            "involvement": "Neither",
            "project": "project-1",
            "workspace": "workspace-1",
            "status": "succeeded",
        },
        {
            "job_id": "job-workspace-only",
            "producer": "",
            "upstream": "",
            "involvement": "",
            "project": "project-2",
            "workspace": "workspace-2",
            "status": "failed",
        },
    ]
