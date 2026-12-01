# Python Lockfiles

CI and container builds install Python packages exclusively from these hashed
lockfiles using `pip install --require-hashes`. Every package pins an exact
version and its SHA-256 wheel/source hashes, so any tampered or unexpected file
on PyPI fails the install.

| File | Contents | Used by |
|---|---|---|
| `runtime.txt` | Runtime dependencies | `Dockerfile` |
| `dev.txt` | Runtime + `dev` extra (`pytest`, `mypy`, `ruff`, `pip-audit`) | CI and local development |
| `build.txt` (from `build.in`) | Build tools (`pip`, `setuptools`) | `Dockerfile` and CI |

`pyproject.toml` remains the source of truth for version ranges. After editing
`pyproject.toml`, regenerate the universal lockfiles with `uv` (covers Linux
amd64/arm64, Docker, Windows, and macOS):

```bash
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --no-header -o requirements/runtime.txt
uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 --generate-hashes --no-header -o requirements/dev.txt

uv pip compile requirements/build.in --universal --python-version 3.12 --generate-hashes --no-header -o requirements/build.txt
```

Add `--upgrade` to bump packages to their latest allowed versions.
`python scripts/check_lock.py` (also enforced in CI) fails if the lockfiles no
longer satisfy `pyproject.toml`.

Install for local development:

```bash
python -m pip install --require-hashes -r requirements/build.txt
python -m pip install --require-hashes --no-deps -r requirements/dev.txt
python -m pip install --no-deps --no-build-isolation -e .
```
