# Markers & JUnit XML

## Using `@pytest.mark.jama`

The `jama` marker is automatically registered by `pytest-jama`, so it works cleanly even with `--strict-markers`.

You can pass **Requirement document keys**, **Test Case document keys**, or **numeric Jama item IDs**:

```python
import pytest


# Single Requirement document key (auto-resolves downstream Test Cases)
@pytest.mark.jama("PROJ-REQ-101")
def test_startup_sequence():
    assert True


# Single Test Case document key
@pytest.mark.jama("PROJ-TC-204")
def test_spi_loopback():
    assert True


# Multiple references on one test
@pytest.mark.jama("PROJ-REQ-102", "PROJ-TC-205")
def test_overcurrent_shutdown():
    assert True


# Numeric Jama item IDs
@pytest.mark.jama(48151, 62342)
def test_watchdog_reset():
    assert True
```

### Class, Module, and Parametrized Tests

Standard pytest marker inheritance works out of the box—markers on a class, module (`pytestmark`), and function are merged and deduplicated automatically:

```python
import pytest


@pytest.mark.jama("PROJ-REQ-200")
class TestRFCalibration:
    @pytest.mark.jama("PROJ-TC-301")
    @pytest.mark.parametrize("freq_mhz", [915, 2400, 5800])
    def test_lo_lock(self, freq_mhz):
        assert freq_mhz > 0
```

Every parametrized instance (`[915]`, `[2400]`, `[5800]`) inherits both `PROJ-REQ-200` and `PROJ-TC-301`.

---

## Automatic JUnit XML Properties

Whenever you run pytest with `--junitxml`, `pytest-jama` automatically writes each marker reference into `item.user_properties`, producing standard JUnit XML `<properties>`:

```bash
pytest --junitxml=report.xml
```

Generated XML excerpt:

```xml
<testcase classname="tests.test_rf" name="test_lo_lock[915]" time="0.014">
  <properties>
    <property name="jama" value="PROJ-REQ-200"/>
    <property name="jama" value="PROJ-TC-301"/>
  </properties>
</testcase>
```

---

## Offline Inspection

You can inspect any JUnit XML file without connecting to Jama Connect:

```bash
pytest-jama inspect report.xml
```

```text
Parsed 4 test(s): 3 with Jama markers, 1 unmarked.

  Jama Ref(s)             | Outcome | Duration | Test
  ------------------------+---------+----------+---------------------------------------
  PROJ-REQ-101            | PASSED  | 0.012s   | tests.test_boot::test_startup_sequence
  PROJ-TC-204             | FAILED  | 0.045s   | tests.test_spi::test_spi_loopback
  PROJ-REQ-200, PROJ-TC-301 | PASSED  | 0.014s   | tests.test_rf::test_lo_lock[915]
```

Pass `--json` for machine-readable output.
