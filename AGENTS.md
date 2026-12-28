# Contributing

Agentic contributions to aiosmtplib must follow the project style. Keep code clear and concise,
and avoid excessive commenting.


# Tests and Validation

All changes must be formatted via ruff and pass linting and typechecks. Use the commands defined
in pyproject.toml via the `poe` command runner, invoked as `uv run poe <task>`. Tasks run against
the project `.venv`, so sync it with `uv sync` first.
