# Contributing

Open a pull request against `main`. Describe the problem, the change, and how
you verified it. Keep changes focused and include regression coverage for
behavior changes. Report vulnerabilities through [SECURITY.md](SECURITY.md).

## Local checks

From the repository root, with Python 3.11+ and [uv](https://docs.astral.sh/uv/):

```sh
cd server
uv sync --frozen --extra dev
uv run --frozen --extra dev ruff check src tests
uv run --frozen --extra dev pytest
```

If your change affects Docker, MCP, or tasks, also run the [Docker quickstart](README.md#5-minute-quickstart)
from the repository root. Use fictional data in examples and tests. Changes
to the base format should include the corresponding update to [AGENTS.md](AGENTS.md).

Source contributions are distributed under [Apache 2.0](LICENSE).
