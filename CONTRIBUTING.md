# Contributing

Open a pull request against `main`. Describe the problem, the change, and how
you verified it. Keep changes focused and include regression coverage for
behavior changes. Report vulnerabilities through [SECURITY.md](SECURITY.md).

Add a line for your change under `## Unreleased` in [CHANGELOG.md](CHANGELOG.md),
with the pull request number. A change to a format agents read or write goes
under `### Changed` and says what a reader sees differently.

## Versions

Versions follow [semantic versioning](https://semver.org/). While the version
is `0.x`, a new feature or a change of format raises the middle number and a
fix raises the last one. A release moves `## Unreleased` to a dated version
heading, sets the same number in `server/pyproject.toml` and in
`server/src/hippocampus_memory/__init__.py`, and is tagged `v<version>` with a
GitHub release carrying the same notes.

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
