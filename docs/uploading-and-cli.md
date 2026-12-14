# Uploading & Dry-Run CLI

`pytest-jama` supports two upload workflows—both powered by the same reconciliation engine:

1. **Live upload** directly at the end of a pytest session (`pytest --jama-upload ...`)
2. **Post-test CLI upload** from one or more JUnit XML files (`pytest-jama upload report.xml ...`)

---

## Dry-Run Mode (`--dry-run`)

Before modifying any Test Cycles or Test Runs in Jama Connect, run with `--dry-run` (CLI) or `--jama-dry-run` (pytest).

In dry-run mode, `pytest-jama`:

- Authenticates and resolves every `@pytest.mark.jama(...)` reference against Jama Connect (read-only `GET` requests).
- Resolves Requirements to their downstream linked Test Cases.
- Fetches existing Test Run statuses (when targeting `--cycle`).
- **Skips all `POST` and `PUT` calls**—nothing is created or modified in Jama.
- Prints a structured table showing **every requirement/reference, its resolved Test Case, Test Run ID, and exact `current -> target` status transition**.

### Example: Dry-Run Against an Existing Test Cycle

```bash
pytest-jama upload report.xml --cycle 12345 --dry-run
```

```text
pytest-jama: DRY-RUN (no changes sent to Jama)
  Target Test Cycle: 12345

  Requirement / Ref | Test Case   | Test Run | Status Change     | Tests
  ------------------+-------------+----------+-------------------+------
  PROJ-REQ-101      | PROJ-TC-101 | 5001     | NOT_RUN -> PASSED | 1
  PROJ-REQ-102      | PROJ-TC-102 | 5002     | PASSED -> FAILED  | 3
  PROJ-TC-204       | PROJ-TC-204 | 5003     | PASSED -> PASSED (unchanged) | 1
```

### Example: Dry-Run Against a Test Plan (New Cycle Preview)

```bash
pytest-jama upload report.xml --plan 9876 --cycle-name "Release 2.1" --dry-run
```

```text
pytest-jama: DRY-RUN (no changes sent to Jama)
  Target Test Plan:  9876 (would create Test Cycle 'Release 2.1')

  Requirement / Ref | Test Case   | Test Run | Status Change    | Tests
  ------------------+-------------+----------+------------------+------
  PROJ-REQ-101      | PROJ-TC-101 | <new>    | <new> -> PASSED  | 1
  PROJ-REQ-102      | PROJ-TC-102 | <new>    | <new> -> FAILED  | 3
```

### JSON Output for CI Pipelines

Add `--json` to emit the full dry-run or upload summary as structured JSON:

```bash
pytest-jama upload report.xml --cycle 12345 --dry-run --json
```

---

## Live Upload During Pytest

=== "Update Existing Test Cycle"

    ```bash
    pytest --jama-upload --jama-cycle 12345
    ```

=== "Create New Test Cycle Under Test Plan"

    ```bash
    pytest \
      --jama-upload \
      --jama-plan 9876 \
      --jama-cycle-name "CI Build #${BUILD_NUMBER}" \
      --jama-test-group 401
    ```

=== "Live Dry-Run Preview"

    ```bash
    pytest --jama-dry-run --jama-cycle 12345
    ```

---

## Post-Test Upload from JUnit XML

Upload one or multiple JUnit XML reports (for example, merged from parallel CI shards):

```bash
pytest-jama upload shard-1.xml shard-2.xml \
  --plan 9876 \
  --cycle-name "Nightly HIL Verification"
```

### Strict Mode for CI

Pass `--strict` to exit with code `2` if any marker references could not be resolved, if a requirement has no linked Test Cases, or if a resolved Test Case is missing from the target Test Cycle:

```bash
pytest-jama upload report.xml --cycle 12345 --strict
```
