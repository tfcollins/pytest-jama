<p align="center">
  <img src="assets/logo.svg" alt="pytest-jama logo" width="110" height="110" />
</p>

# pytest-jama

**Seamless Jama Connect requirement traceability and automated test result uploads for pytest.**

Link your pytest suite to Jama Connect requirements or test cases using `@pytest.mark.jama(...)`, automatically embed traceability metadata in JUnit XML reports, preview every status change in `--dry-run` mode, and upload results either live after pytest finishes or asynchronously from CI artifacts.

!!! note "Disclaimer"
    `pytest-jama` is an independent, community-maintained project and is **not** affiliated with, sponsored by, endorsed by, or reviewed by **Jama Software**. Jama and Jama Connect are trademarks of Jama Software, Inc.

---

## Why `pytest-jama`?

<div class="grid cards" markdown>

-   :material-tag-multiple:{ .lg .middle } **Requirement & Test Case Markers**

    ---

    Tag tests with `@pytest.mark.jama("PROJ-REQ-101")` or `@pytest.mark.jama("PROJ-TC-204")`. Requirements are automatically resolved to their downstream Jama Test Cases.

-   :material-file-xml-box:{ .lg .middle } **Zero-Friction JUnit XML**

    ---

    Markers are automatically exported as `<property name="jama" value="..."/>` in pytest's standard `--junitxml` reports—ideal for air-gapped labs or staged CI pipelines.

-   :material-eye-check:{ .lg .middle } **Safe `--dry-run` Previews**

    ---

    See a clear table of every requirement, resolved Test Case, Test Run ID, and `current -> target` status change before touching Jama Connect.

-   :material-cloud-upload:{ .lg .middle } **Live or Post-Test Uploads**

    ---

    Upload automatically at the end of a pytest session (`--jama-upload`) or manually from one or more JUnit XML files using the `pytest-jama` CLI.

</div>

---

## How It Works

```mermaid
flowchart LR
    A["Pytest Suite<br/>@pytest.mark.jama(...)"] --> B["pytest-jama Plugin"]
    B -->|"item.user_properties"| C["JUnit XML Report<br/>(--junitxml)"]
    B -->|"--jama-upload / --jama-dry-run"| E["Upload & Reconciliation Engine"]
    C --> D["pytest-jama CLI<br/>(upload / inspect)"]
    D --> E
    E -->|"REST v1 (OAuth2 / Basic)"| F["Jama Connect<br/>Test Cycles & Test Runs"]
```

---

## 30-Second Quickstart

=== "1. Mark Tests"

    ```python
    import pytest


    @pytest.mark.jama("PROJ-REQ-101")
    def test_power_on_self_test():
        assert True


    @pytest.mark.jama("PROJ-TC-204", "PROJ-REQ-102")
    def test_voltage_telemetry():
        assert 3.25 <= 3.30 <= 3.35
    ```

=== "2. Run & Preview (Dry-Run)"

    ```bash
    # Run tests and generate JUnit XML
    pytest --junitxml=report.xml

    # Preview which Jama requirements / test runs will change
    pytest-jama upload report.xml --cycle 12345 --dry-run
    ```

=== "3. Upload Results"

    ```bash
    # Upload from JUnit XML
    pytest-jama upload report.xml --cycle 12345

    # Or upload directly during pytest execution
    pytest --jama-upload --jama-plan 9876 --jama-cycle-name "Release 2.1"
    ```

Ready to set up your credentials? Head to [Getting Started](getting-started.md).
