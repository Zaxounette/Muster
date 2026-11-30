# Python lockfiles

The image and CI install Python packages only from these files, with
`pip install --require-hashes`: every package has an exact version and the
SHA-256 of each of its files, so a changed or replaced file on PyPI fails the
install instead of entering the build.

| File | Contents | Used by |
|---|---|---|
| `runtime.txt` | the runtime dependencies | the Dockerfile |
| `dev.txt` | the same, plus the `dev` extra (tests, mypy, ruff, pip-audit) | CI jobs and local development |
| `build.txt` (from `build.in`) | pip, and setuptools to build the project | the Dockerfile and CI, before the others |

`pyproject.toml` stays the source of the version ranges. After a change there,
regenerate the files (uv makes one lock that is right for Linux amd64 and
arm64, the image, and for Windows and macOS development):

```bash
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --no-header -o requirements/runtime.txt
uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 --generate-hashes --no-header -o requirements/dev.txt

uv pip compile requirements/build.in --universal --python-version 3.12 --generate-hashes --no-header -o requirements/build.txt
```

To move every package to its newest allowed version, add `--upgrade`.
`python scripts/check_lock.py` (also a CI step) fails when the files no longer
satisfy `pyproject.toml`.

Install for development:

```bash
pip install --require-hashes -r requirements/build.txt
pip install --require-hashes --no-deps -r requirements/dev.txt
pip install --no-deps --no-build-isolation -e .
```
