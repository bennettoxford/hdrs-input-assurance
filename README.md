# Output checking workload

Classify job-server output-producing jobs, join them to existing Airlock CSV exports and build one
self-contained interactive HTML report.

## Airlock data

Airlock extraction scripts are in [a branch from a fork of airlock](https://github.com/bennettoxford/airlock-hdrs-input-checking/tree/rw/extract-operational-data). Place the two exports in `data/` as `airlock-requests.csv` and `airlock-files.csv`. Git ignores this directory.

## Classify producing jobs

See instructions [here](https://github.com/opensafely-core/job-server/blob/main/DEVELOPERS.md#restoring-backups) to get a scrubbed version of the job-server PostgreSQL database. Restore it locally with:

```bash
# From the job-server repository root
just docker/restore-db jobserver_scrubbed.dump

# Or if the database is already restored, just start it with
just docker/db
```

From the root of this repo, run the classifier.

```bash
just classify
```

The classifier defaults to the local job-server database on port 6543. Set `DATABASE_URL` to
use a different connection.

The classifier reads `data/airlock-files.csv` and writes `data/producer-methods.csv` with each
matched job's project, workspace, status, producing tool, upstream tools, and dataset or
measures involvement. Upstream tool names are joined with `+` and exclude the producing tool.

## Build the report

```bash
just build
```

`just build` reads the two Airlock CSVs and `data/producer-methods.csv` and writes
`data/report.html`. Use `just run` to classify jobs and build the report in one step.

## Tests

- `just test` runs the Python tests.
- `just test-report-browser` tests the report in headless Chrome or Chromium using synthetic data.
- `just test-report` runs both test suites, then builds and audits a report using the CSVs in `data/`.
- `just audit-report data/report.html` checks an existing report against its source CSVs.
