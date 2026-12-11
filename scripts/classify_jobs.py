"""Classify the methods used to create jobs

For each job id extracted from airlock, we lookup:
- the project and workspace it was run in
- the job's status
- the tool that produced the output
- the upstream tools that contributed to it
- whether the workflow generated datasets, measures, both, or neither
"""

import csv
import os
import shlex
import sys
from functools import cache, lru_cache
from pathlib import Path

import psycopg
import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
AIRLOCK_FILES = DATA_DIR / "airlock-files.csv"
OUTPUT = DATA_DIR / "producer-methods.csv"
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgres://user:pass@localhost:6543/jobserver"
)
TOOL_LABELS = {
    "r": "R",
    "python": "Python",
    "stata-mp": "Stata",
}


def workflow_involvement(methods):
    """Classify a workflow as generating datasets, measures, both, or neither."""
    return {
        (True, False): "Dataset only",
        (False, True): "Measures only",
        (True, True): "Both",
        (False, False): "Neither",
    }[("generate-dataset" in methods, "generate-measures" in methods)]


def creation_method(command):
    """The tool that created the file output"""
    tokens = shlex.split(command.lower())
    executable = tokens[0].split(":", 1)[0]
    if executable == "ehrql":
        assert len(tokens) > 1 and tokens[1] in {
            "generate-dataset",
            "generate-measures",
        }
        return tokens[1]
    return executable


@lru_cache
def classifier(project_yaml):
    """Loads the project yaml and returns a function that classifies jobs in that project."""
    actions = (yaml.load(project_yaml, Loader=yaml.CSafeLoader) or {}).get(
        "actions", {}
    )

    @cache
    def ancestry(name):
        """Recursively find all tools contributing to the given action"""
        node = actions[name]
        needs = node.get("needs", [])
        if needs is None:
            needs = []
        if not isinstance(needs, list):
            raise TypeError("Malformed dependencies")
        methods = {creation_method(node.get("run"))}
        for dependency in needs:
            methods.update(ancestry(dependency))
        return methods

    def classify(action, command):
        tool = creation_method(command)
        parents = set()
        for dependency in actions[action].get("needs") or []:
            parents.update(ancestry(dependency))

        # We remove the creation tool from the upstream tools for simplicity
        upstream = sorted(
            TOOL_LABELS.get(parent, parent) for parent in parents - {tool}
        )
        producer = TOOL_LABELS.get(tool, tool)
        return producer, "+".join(upstream), workflow_involvement(parents | {tool})

    return classify


def job_ids_from_airlock():
    """Read job_ids from the airlock files.csv"""
    if not AIRLOCK_FILES.exists():
        print(f"Missing {AIRLOCK_FILES}")
        sys.exit(0)
    with AIRLOCK_FILES.open(newline="", encoding="utf-8-sig") as stream:
        return {row["job_id"] for row in csv.DictReader(stream) if row["job_id"]}


def job_methods(job_ids):
    methods = {}
    for so_far, (project_yaml, jobs) in enumerate(requests(), start=1):
        if so_far % 500 == 0:
            print(
                f"Scanned {so_far:,} projects… found {len(methods):,} jobs", flush=True
            )
        relevant_jobs = [job for job in jobs if job[0] in job_ids]
        if not relevant_jobs:
            continue
        describe = classifier(project_yaml)
        for job, action, command in relevant_jobs:
            if job in methods:
                raise ValueError("Duplicate job in cached method evidence")
            methods[job] = describe(action, command)
    return methods


def requests():
    """Stream (project_definition, jobs) pairs for jobs since 2024-03-01 UTC."""
    print("Fetching jobs since 2024-03-01 UTC…", flush=True)
    with psycopg.connect(DATABASE_URL) as db:
        db.read_only = True
        with db.cursor(name="job_categories") as cursor:
            cursor.execute(
                "SELECT jr.project_definition, "
                "json_agg(json_build_array(j.identifier, j.action, j.run_command) ORDER BY j.id) "
                "FROM jobserver_job j JOIN jobserver_jobrequest jr ON jr.id=j.job_request_id "
                "WHERE j.created_at >= '2024-03-01 00:00:00+00'::timestamptz "
                "GROUP BY jr.id ORDER BY jr.id"
            )
            yield from cursor


def job_metadata(job_ids):
    """Find project, workspace and status for each matching job."""
    with psycopg.connect(DATABASE_URL) as db:
        db.read_only = True
        with db.cursor() as cursor:
            cursor.execute(
                "SELECT j.identifier, p.slug, w.name, j.status "
                "FROM jobserver_job j "
                "JOIN jobserver_jobrequest jr ON jr.id=j.job_request_id "
                "LEFT JOIN jobserver_workspace w ON w.id=jr.workspace_id "
                "LEFT JOIN jobserver_project p ON p.id=w.project_id "
                "WHERE j.identifier = ANY(%s) ORDER BY j.identifier",
                (sorted(job_ids),),
            )
            rows = cursor.fetchall()
    return {
        job: (project, workspace, "succeeded" if status == "0" else status.lower())
        for job, project, workspace, status in rows
    }


def export_job_methods():
    job_ids = job_ids_from_airlock()
    metadata = job_metadata(job_ids)
    methods = job_methods(job_ids)
    jobs = sorted(methods.keys() | metadata.keys())

    with OUTPUT.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "job_id",
                "producer",
                "upstream",
                "involvement",
                "project",
                "workspace",
                "status",
            ]
        )
        for job in jobs:
            producer, upstream, involvement = methods.get(job, ("", "", ""))
            project, workspace, status = metadata.get(job, ("", "", ""))
            writer.writerow(
                (
                    job,
                    producer,
                    upstream,
                    involvement,
                    project,
                    workspace,
                    status,
                )
            )
    print(f"Wrote {len(jobs):,} jobs to {OUTPUT}")


if __name__ == "__main__":
    export_job_methods()
