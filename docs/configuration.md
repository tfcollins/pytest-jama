# Configuration Reference

## Precedence

Settings are resolved in the following order (highest priority first):

1. **CLI flags** (`--jama-*` in pytest, or `--*` in `pytest-jama`)
2. **Environment variables** (`JAMA_*`)
3. **Pytest INI options** (`pyproject.toml` `[tool.pytest.ini_options]` or `pytest.ini`)

---

## Options Matrix

| Setting | Pytest Flag | CLI Flag | Environment Variable | Pytest INI Key |
| --- | --- | --- | --- | --- |
| Jama Base URL | `--jama-url` | `--url` | `JAMA_URL` | `jama_url` |
| OAuth2 Client ID | `--jama-client-id` | `--client-id` | `JAMA_CLIENT_ID` | — |
| OAuth2 Client Secret | `--jama-client-secret` | `--client-secret` | `JAMA_CLIENT_SECRET` | — |
| Basic Auth Username | `--jama-username` | `--username` | `JAMA_USERNAME` | — |
| Basic Auth Password | `--jama-password` | `--password` | `JAMA_PASSWORD` | — |
| Project ID | `--jama-project` | `--project` | `JAMA_PROJECT_ID` | `jama_project` |
| Test Plan ID | `--jama-plan` | `--plan` | `JAMA_TEST_PLAN_ID` | `jama_plan` |
| Test Cycle ID | `--jama-cycle` | `--cycle` | `JAMA_TEST_CYCLE_ID` | `jama_cycle` |
| New Cycle Name | `--jama-cycle-name` | `--cycle-name` | `JAMA_CYCLE_NAME` | `jama_cycle_name` |
| Test Group IDs | `--jama-test-group` | `--test-group` | `JAMA_TEST_GROUP_IDS` | `jama_test_groups` |
| Skip Status Mapping | `--jama-skip-status` | `--skip-status` | `JAMA_SKIP_STATUS` | `jama_skip_status` |
| SSL Verification | `--jama-no-verify-ssl` | `--no-verify-ssl` | `JAMA_VERIFY_SSL` | `jama_verify_ssl` |
| Custom Test Run Fields | `--jama-field k=v` | `--field k=v` | `JAMA_CUSTOM_FIELDS` | `jama_custom_fields` |
| Attach JUnit XML | `--jama-attach-junit` | `--attach-junit` | — | — |
| Disable Build Metadata | `--jama-no-build-metadata` | `--no-build-metadata` | `JAMA_INCLUDE_BUILD_METADATA` | `jama_include_build_metadata` |
| Dry-Run Mode | `--jama-dry-run` | `--dry-run` | — | — |

### Example `pyproject.toml`

```toml
[tool.pytest.ini_options]
jama_url = "https://company.jamacloud.com"
jama_project = "42"
jama_plan = "9876"
jama_skip_status = "NOT_RUN"
```

!!! tip "Keep Secrets Out of `pyproject.toml`"
    Always supply `JAMA_CLIENT_ID` / `JAMA_CLIENT_SECRET` (or `JAMA_USERNAME` / `JAMA_PASSWORD`) via environment variables or CI secrets rather than committing them to config files.

---

## Outcome Mapping & Aggregation Rules

### Pytest Outcome to Jama Status

| Pytest / JUnit Outcome | Jama `testRunStatus` |
| --- | --- |
| `passed` | `PASSED` |
| `failed` | `FAILED` |
| `error` | `FAILED` |
| `skipped` | `NOT_RUN` (default), `BLOCKED`, or `IGNORE` via `--skip-status` |

### Multi-Test Aggregation

When multiple pytest tests (or parametrized test instances) map to the same Jama Test Case, `pytest-jama` aggregates them using **worst-case precedence**:

```text
FAILED  >  BLOCKED  >  PASSED  >  INPROGRESS  >  NOT_RUN
```

- **Duration**: Sum of all contributing test durations in milliseconds.
- **Actual Results**: Formatted summary listing every contributing pytest nodeid, its outcome, duration, and any failure traceback snippet.
