# Contributing to Muster

Thanks for contributing to Muster!

## License

Muster is licensed under the [Apache License 2.0](LICENSE). By opening a pull
request, you agree to license your contribution under the Apache License 2.0
(Section 5).

## Local Setup

### Prerequisites

- Python 3.12+
- Node.js 24+
- Git

### Backend (Python / FastAPI)

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install --require-hashes -r requirements/build.txt
python -m pip install --require-hashes --no-deps -r requirements/dev.txt
python -m pip install --no-deps --no-build-isolation -e .
```

Start the API against the built-in synthetic demo tenant (no vendor
credentials needed):

```bash
MUSTER_ENV=dev MUSTER_CONNECTORS=demo_data MUSTER_ALLOW_OPEN_API=true uvicorn muster.main:app --port 8080
```

### Frontend (React / Vite / TypeScript)

```bash
cd frontend
npm ci
npm run dev      # http://localhost:5173 (proxies /api to http://localhost:8080)
```

Build the static bundle served by FastAPI at `/ui/`:

```bash
cd frontend && npm run build
```

## Tests and Linters

Run the CI checks locally before opening a pull request:

```bash
# Backend
python scripts/check_lock.py
ruff check src tests migrations
mypy src
python -m pytest
python -m muster.spec_test specs/acme.yaml specs/acme.tests.yaml

# Frontend
cd frontend
npm run typecheck
npm run lint
npm run build
```

On Windows, you can run `.\scripts\verify_local.ps1 -Frontend` from the
repository root.

To run the Playwright end-to-end suite after building the frontend:

```bash
cd frontend
npx playwright install chromium
npm run e2e
```

## Pull Request Guidelines

- Keep each pull request focused on one logical change.
- Add or update tests for every behavior change or bug fix.
- Keep all integrations **strictly read-only** toward external vendors.
- If you update dependencies in `pyproject.toml`, regenerate the hashed
  lockfiles as described in [requirements/README.md](requirements/README.md).
- Do not bump the package version (`pyproject.toml`, `src/muster/__init__.py`,
  `frontend/package.json`, `deploy/compose.production.yaml`) outside a release
  pull request.
- Follow our [Code of Conduct](CODE_OF_CONDUCT.md).
