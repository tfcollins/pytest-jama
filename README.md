<p align="center">
  <img src="docs/assets/logo.svg" alt="pytest-jama logo" width="110" height="110" />
</p>

<h1 align="center">pytest-jama</h1>

A lightweight **pytest plugin** and **standalone CLI** for linking automated tests to **Jama Connect** requirements and test cases, emitting traceability properties into JUnit XML reports, and uploading test results to Jama Connect Test Cycles.

> **Disclaimer:** `pytest-jama` is an independent, community-maintained project and is **not** affiliated with, sponsored by, endorsed by, or reviewed by **Jama Software**. Jama and Jama Connect are trademarks of Jama Software, Inc.

## Features

- **`@pytest.mark.jama(...)` markers**: Reference Jama **Requirement** or **Test Case** document keys (e.g., `PROJ-REQ-101`, `PROJ-TC-204`) or numeric item IDs on functions, classes, or modules.
- **Automatic Requirement-to-Test-Case resolution**: When a marker points to a Requirement, `pytest-jama` automatically resolves downstream linked Test Cases via Jama's REST v1 API.
- **Native JUnit XML integration**: Automatically attaches `<property name="jama" value="..."/>` to every marked `<testcase>` when running `pytest --junitxml=report.xml`.
- **Two upload workflows**:
  - **Live upload** right after tests finish: `pytest --jama-upload --jama-cycle 12345`
  - **Manual / CI post-test CLI** from JUnit XML: `pytest-jama upload report.xml --cycle 12345`
- **Rich `--dry-run` preview**: Inspect exactly which requirements, Test Cases, and Test Runs will change—and their `current -> target` status transitions—without mutating Jama.
- **Flexible Test Cycle targeting**: Update an existing Test Cycle (`--cycle`) or create a new Test Cycle under a Test Plan (`--plan`).
- **OAuth2 & Basic Auth**: Lightweight `httpx`-based REST v1 client with pagination, automatic token refresh, and rate-limit retries.

## Quickstart

```bash
uv pip install -e .
```

Annotate your tests:

```python
import pytest


@pytest.mark.jama("PROJ-REQ-101")
def test_boot_sequence():
    assert True


@pytest.mark.jama("PROJ-TC-204", "PROJ-REQ-102")
def test_voltage_margin():
    assert True
```

Run pytest and generate a JUnit XML report:

```bash
pytest --junitxml=report.xml
```

Preview changes with `--dry-run`, then upload:

```bash
export JAMA_URL="https://company.jamacloud.com"
export JAMA_CLIENT_ID="your-client-id"
export JAMA_CLIENT_SECRET="your-client-secret"

# Offline inspection of markers in JUnit XML
pytest-jama inspect report.xml

# Dry-run: see which requirements / test runs will change and to what
pytest-jama upload report.xml --cycle 12345 --dry-run

# Live upload
pytest-jama upload report.xml --cycle 12345
```

Or upload directly at the end of a pytest run:

```bash
pytest --jama-upload --jama-plan 9876 --jama-cycle-name "Nightly Build #42"
```

## Documentation

Build or serve the MkDocs Material documentation locally:

```bash
uv run --extra docs mkdocs serve
```
