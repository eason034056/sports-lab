# sports-lab

Monorepo for sports analytics and betting research.

## Structure

- `packages/` - Python packages (uv workspace)
- `apps/` - Frontend applications (pnpm workspace)
- `scripts/` - Build and validation scripts

## Development

### Python

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

### Node

```bash
pnpm install
pnpm -r test
pnpm -r lint
```

### Data Guard

Check for data files and secrets:

```bash
python scripts/check_no_data.py .
```

## CI

All pull requests run:
- `python` - Python linting and tests
- `node` - Node linting and tests
- `data-guard` - Blocks data files and secrets
- `qa-gate` - Requires QA approval before merge
