# Contributing to Muster

Thank you for your interest in contributing to Muster.

## License

Muster is licensed under the [Apache License 2.0](LICENSE). By submitting a
pull request, you agree that your contribution is licensed under the Apache
License 2.0 (as described in Section 5 of the license).

## Local Development Setup

### Prerequisites

- Python 3.12+
- Node.js 25+
- Git

### Backend (Python / FastAPI)

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install --require-hashes -r requirements/build.txt
pip install --require-hashes --no-deps -r requirements/dev.txt
pip install --no-deps --no-build-isolation -e .
```

Start the API with the built-in synthetic demo tenant (no vendor credentials
required):

```bash
MUSTER_ENV=dev MUSTER_CONNECTORS=demo_data MUSTER_ALLOW_OPEN_API=true uvicorn muster.main:app --port 8080
```

### Frontend (React / Vite / TypeScript)

```bash
cd frontend
npm ci
npm run dev      # http://localhost:5173 (proxies /api to http://localhost:8080)
```

To build the static bundle served by FastAPI at `/ui/`:

```bash
cd frontend && npm run build
```

## Running Tests and Linters

Run the same checks that CI enforces before opening a pull request:

```bash
# Backend
python scripts/check_lock.py
ruff check src tests migrations
mypy src
python -m pytest -p no:warnings
python -m muster.spec_test specs/acme.yaml specs/acme.tests.yaml

# Frontend
cd frontend
npm run typecheck
npm run lint
npm run build
```

On Windows, you can also run `.\scripts\verify_local.ps1 -Frontend` from the
repository root.

To run end-to-end Playwright tests after building the frontend:

```bash
cd frontend
npx playwright install chromium
npm run e2e
```

## Pull Request Guidelines

- Keep pull requests focused on one logical change.
- Add or update tests for every behavior change or bug fix.
- All connectors must remain **strictly read-only** toward external vendors.
- If you change dependencies in `pyproject.toml`, regenerate the hashed
  lockfiles as documented in [requirements/README.md](requirements/README.md).
- Do not change the package version (`pyproject.toml`, `src/muster/__init__.py`,
  `frontend/package.json`, `deploy/compose.production.yaml`) outside a release
  pull request.
- Follow the [Code of Conduct](CODE_OF_CONDUCT.md).
