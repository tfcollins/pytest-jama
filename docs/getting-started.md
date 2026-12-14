# Getting Started

## Installation

`pytest-jama` requires **Python 3.10+** and has a minimal runtime footprint (`pytest` and `httpx`).

=== "uv"

    ```bash
    uv pip install pytest-jama
    ```

=== "pip"

    ```bash
    pip install pytest-jama
    ```

=== "From source (editable)"

    ```bash
    git clone https://github.com/tfcollins/pytest-jama.git
    cd pytest-jama
    uv sync --extra dev --extra docs
    ```

Once installed, pytest automatically discovers the `jama` plugin via the `pytest11` entry point—no `conftest.py` boilerplate is required.

---

## Jama Connect API Credentials

### OAuth 2.0 Client Credentials (Recommended)

1. Log in to your Jama Connect instance.
2. Open your **User Profile** and select **Set API Credentials**.
3. Create a new credential pair and copy the **Client ID** and **Client Secret**.

!!! note "License Requirement"
    The user account associated with your API credentials must have a **Named Creator** license with **REST API access** enabled by your Jama administrator.

Export your credentials as environment variables:

```bash
export JAMA_URL="https://your-company.jamacloud.com"
export JAMA_CLIENT_ID="your-client-id"
export JAMA_CLIENT_SECRET="your-client-secret"
```

### Basic Authentication (Fallback)

If your self-hosted Jama instance uses Basic Auth:

```bash
export JAMA_URL="https://jama.internal.company.com"
export JAMA_USERNAME="your-username"
export JAMA_PASSWORD="your-password"
```

---

## Verify Connectivity

Use the built-in `check-auth` command to confirm your URL and credentials work before running an upload:

```bash
pytest-jama check-auth
```

Example output:

```text
Authenticated successfully to https://your-company.jamacloud.com as Ada Lovelace (alovelace).
```
