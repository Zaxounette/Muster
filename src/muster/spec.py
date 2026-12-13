from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import cel_expr_python.cel as cel  # type: ignore[import-untyped]
import yaml

ALLOWED_COMPARE = (ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Gt, ast.GtE, ast.Lt, ast.LtE)
ALLOWED_BOOL = (ast.And, ast.Or)
ALLOWED_UNARY = (ast.Not,)

_CEL_KEYWORDS = frozenset({
    "true", "false", "null", "in", "as", "break", "const", "continue", "else",
    "for", "function", "if", "import", "let", "loop", "package", "namespace",
    "return", "var", "void", "while",
})

_CEL_MACROS = frozenset({"all", "exists", "exists_one", "filter", "map"})

_TOP_KEYS = frozenset({
    "tenant",
    "sla_minutes",
    "leaver_sla_minutes",
    "mover_overlap_minutes",
    "connector_grace_minutes",
    "baselines",
    "personas",
})
_BASELINE_KEYS = frozenset({"id", "when", "grant"})
_GRANT_KEYS = frozenset({
    "app", "group", "path", "binding", "scope", "role", "pool", "principal_group", "expected_ou",
})


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class GrantTarget:
    app: str
    group: str
    path: str = "auto"
    binding: str | None = None
    scope: str | None = None
    role: str | None = None
    # D3: Workforce Identity Federation. The pool id, and the group value that
    # the pool maps from the IdP (default: the group name).
    pool: str | None = None
    principal_group: str | None = None
    expected_ou: str | None = None


@dataclass(frozen=True)
class Baseline:
    id: str
    when: str
    grants: tuple[GrantTarget, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Spec:
    tenant: str
    sla_minutes: int
    baselines: tuple[Baseline, ...]
    raw: dict[str, Any]
    # Minutes a leaver's access may take to go before it is stuck. Defaults to
    # the joiner SLA.
    leaver_sla: int | None = None
    # Minutes a mover's old access may overlap with the new before it is stuck.
    mover_overlap: int | None = None
    # Optional per-connector grace period overrides in minutes (>= 0).
    connector_grace_minutes: dict[str, int] = field(default_factory=dict)

    @property
    def leaver_sla_minutes(self) -> int:
        return self.leaver_sla if self.leaver_sla is not None else self.sla_minutes

    @property
    def mover_overlap_minutes(self) -> int:
        return self.mover_overlap if self.mover_overlap is not None else self.sla_minutes


def load_spec(path: str | Path) -> Spec:
    text = Path(path).read_text(encoding="utf-8")
    return parse_spec(yaml.safe_load(text))


def _check_structured(value: object, field_name: str, bid: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if any(ch in text for ch in ("?", "#", "\\")) or any(ch.isspace() for ch in text) or ".." in text.split("/"):
        raise SpecError(f"baseline {bid}: {field_name} {text!r} contains invalid characters or path traversal")
    return text


def parse_spec(data: dict[str, Any]) -> Spec:
    if not isinstance(data, dict):
        raise SpecError("spec must be a mapping")
    unknown_top = sorted(str(k) for k in data.keys() if k not in _TOP_KEYS)
    if unknown_top:
        raise SpecError(f"unknown spec key(s): {', '.join(unknown_top)}")
    tenant = data.get("tenant")
    if not isinstance(tenant, str) or not tenant:
        raise SpecError("tenant is required")
    sla = data.get("sla_minutes", 60)
    if isinstance(sla, bool) or not isinstance(sla, int) or sla < 0:
        raise SpecError("sla_minutes must be a non-negative integer")
    leaver_sla = data.get("leaver_sla_minutes")
    if leaver_sla is not None and (isinstance(leaver_sla, bool) or not isinstance(leaver_sla, int) or leaver_sla < 0):
        raise SpecError("leaver_sla_minutes must be a non-negative integer")
    overlap = data.get("mover_overlap_minutes")
    if overlap is not None and (isinstance(overlap, bool) or not isinstance(overlap, int) or overlap < 0):
        raise SpecError("mover_overlap_minutes must be a non-negative integer")
    raw_conn_grace = data.get("connector_grace_minutes")
    connector_grace: dict[str, int] = {}
    if raw_conn_grace is not None:
        if not isinstance(raw_conn_grace, dict):
            raise SpecError("connector_grace_minutes must be a mapping")
        for k, v in raw_conn_grace.items():
            if not isinstance(k, str) or not k.strip():
                raise SpecError("connector_grace_minutes keys must be non-empty strings")
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise SpecError(f"connector_grace_minutes[{k!r}] must be a non-negative integer")
            connector_grace[k.strip().lower()] = v

    baselines: list[Baseline] = []
    seen_ids: set[str] = set()
    raw_baselines = data.get("baselines") or []
    if not isinstance(raw_baselines, list):
        raise SpecError("baselines must be a list")
    for raw_baseline in raw_baselines:
        if not isinstance(raw_baseline, dict):
            raise SpecError("each baseline must be a mapping (id, when, grant)")
        bid = raw_baseline.get("id")
        when = raw_baseline.get("when")
        if not isinstance(bid, str) or not bid:
            raise SpecError("each baseline needs an id")
        if bid in seen_ids:
            raise SpecError(f"duplicate baseline id: {bid}")
        seen_ids.add(bid)
        unknown_base = sorted(str(k) for k in raw_baseline.keys() if k not in _BASELINE_KEYS)
        if unknown_base:
            raise SpecError(f"baseline {bid}: unknown key(s): {', '.join(unknown_base)}")
        if not isinstance(when, str) or not when:
            raise SpecError(f"baseline {bid} needs a when expression")
        try:
            _compile_when(when)
        except SpecError as exc:
            raise SpecError(f"baseline {bid}: {exc}") from exc

        targets: list[GrantTarget] = []
        raw_targets = raw_baseline.get("grant") or []
        if not isinstance(raw_targets, list):
            raise SpecError(f"baseline {bid}: grant must be a list")
        for raw_target in raw_targets:
            if not isinstance(raw_target, dict):
                raise SpecError(f"baseline {bid}: each grant must be a mapping (app, group, ...)")
            unknown_grant = sorted(str(k) for k in raw_target.keys() if k not in _GRANT_KEYS)
            if unknown_grant:
                raise SpecError(f"baseline {bid}: unknown grant key(s): {', '.join(unknown_grant)}")
            app = raw_target.get("app")
            group = raw_target.get("group")
            if not app or not group:
                raise SpecError(f"baseline {bid}: each grant needs app and group")
            targets.append(
                GrantTarget(
                    app=str(app),
                    group=str(group),
                    path=str(raw_target.get("path", "auto")),
                    binding=_check_structured(raw_target.get("binding"), "binding", bid),
                    scope=_check_structured(raw_target.get("scope"), "scope", bid),
                    role=_check_structured(raw_target.get("role"), "role", bid),
                    pool=_check_structured(raw_target.get("pool"), "pool", bid),
                    principal_group=raw_target.get("principal_group"),
                    expected_ou=raw_target.get("expected_ou"),
                )
            )
        if not targets:
            raise SpecError(f"baseline {bid} has no grants")
        baselines.append(Baseline(id=bid, when=when, grants=tuple(targets)))

    if not baselines:
        raise SpecError("spec has no baselines")
    return Spec(
        tenant=tenant,
        sla_minutes=sla,
        baselines=tuple(baselines),
        raw=data,
        leaver_sla=leaver_sla,
        mover_overlap=overlap,
        connector_grace_minutes=connector_grace,
    )


def spec_to_dict(spec: Spec) -> dict[str, Any]:
    """Serialize a Spec back into its canonical YAML-compatible mapping."""
    out: dict[str, Any] = {
        "tenant": spec.tenant,
        "sla_minutes": spec.sla_minutes,
    }
    if spec.leaver_sla is not None:
        out["leaver_sla_minutes"] = spec.leaver_sla
    if spec.mover_overlap is not None:
        out["mover_overlap_minutes"] = spec.mover_overlap
    if spec.connector_grace_minutes:
        out["connector_grace_minutes"] = dict(sorted(spec.connector_grace_minutes.items()))
    baselines_out: list[dict[str, Any]] = []
    for b in spec.baselines:
        grants_out: list[dict[str, Any]] = []
        for g in b.grants:
            entry: dict[str, Any] = {"app": g.app, "group": g.group}
            if g.path != "auto":
                entry["path"] = g.path
            if g.binding is not None:
                entry["binding"] = g.binding
            if g.scope is not None:
                entry["scope"] = g.scope
            if g.role is not None:
                entry["role"] = g.role
            if g.pool is not None:
                entry["pool"] = g.pool
            if g.principal_group is not None:
                entry["principal_group"] = g.principal_group
            if g.expected_ou is not None:
                entry["expected_ou"] = g.expected_ou
            grants_out.append(entry)
        baselines_out.append({"id": b.id, "when": b.when, "grant": grants_out})
    out["baselines"] = baselines_out
    return out


def spec_to_yaml(spec: Spec) -> str:
    """Serialize a Spec into canonical YAML."""
    return yaml.safe_dump(spec_to_dict(spec), sort_keys=False)


# #38: a `when` is one line of conditions; 2000 characters is the API limit too.
MAX_WHEN_CHARS = 2000


def _skip_cel_string(expr: str, pos: int, quote: str, raw: bool) -> int:
    """Return index after a CEL string/bytes literal starting at pos."""
    n = len(expr)
    triple = expr[pos:pos + 3] == quote * 3
    delim = quote * 3 if triple else quote
    i = pos + len(delim)
    while i < n:
        if not raw and expr[i] == "\\":
            i += 2
            continue
        if expr[i:i + len(delim)] == delim:
            return i + len(delim)
        i += 1
    return n


def _cel_variables(expr: str) -> frozenset[str]:
    """Extract top-level variable names referenced in a CEL expression.

    Excludes CEL comprehension loop variables (e.g. ``g`` in
    ``groups.exists(g, g == "eng")``).
    """
    names: set[str] = set()
    bound_stack: list[tuple[int, str]] = []
    depth = 0
    n = len(expr)
    i = 0
    while i < n:
        ch = expr[i]
        if ch == "/" and i + 1 < n and expr[i + 1] == "/":
            nl = expr.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch in ("r", "R", "b", "B") and i + 1 < n and expr[i + 1] in ('"', "'"):
            i = _skip_cel_string(expr, i + 1, expr[i + 1], raw=ch in ("r", "R"))
            continue
        if ch in ('"', "'"):
            i = _skip_cel_string(expr, i, ch, raw=False)
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            while bound_stack and bound_stack[-1][0] >= depth:
                bound_stack.pop()
            depth = max(0, depth - 1)
            i += 1
            continue
        if ch.isdigit():
            while i < n and (expr[i].isalnum() or expr[i] == "_"):
                i += 1
            continue
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (expr[i].isalnum() or expr[i] == "_"):
                i += 1
            ident = expr[start:i]
            j = start - 1
            while j >= 0 and expr[j].isspace():
                j -= 1
            k = i
            while k < n and expr[k].isspace():
                k += 1
            is_member = j >= 0 and expr[j] == "."
            is_call = k < n and expr[k] == "("
            if is_member and is_call and ident in _CEL_MACROS:
                # Macro call `<target>.<macro>(<loop_var>, ...)`: record loop_var at depth + 1.
                p = k + 1
                while p < n and expr[p].isspace():
                    p += 1
                if p < n and (expr[p].isalpha() or expr[p] == "_"):
                    vstart = p
                    while p < n and (expr[p].isalnum() or expr[p] == "_"):
                        p += 1
                    loop_var = expr[vstart:p]
                    while p < n and expr[p].isspace():
                        p += 1
                    if p < n and expr[p] == ",":
                        bound_stack.append((depth + 1, loop_var))
            elif not is_member and not is_call and ident not in _CEL_KEYWORDS:
                if not any(v == ident for _, v in bound_stack):
                    names.add(ident)
            continue
        i += 1
    return frozenset(names)


def _legacy_ast_to_cel(node: ast.AST) -> str:
    """Render a validated legacy Python-subset AST node as a CEL expression."""
    if isinstance(node, ast.BoolOp):
        op_str = " && " if isinstance(node.op, ast.And) else " || "
        return "(" + op_str.join(_legacy_ast_to_cel(v) for v in node.values) + ")"
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return f"!({_legacy_ast_to_cel(node.operand)})"
    if isinstance(node, ast.Compare):
        parts: list[str] = []
        left_str = _legacy_ast_to_cel(node.left)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right_str = _legacy_ast_to_cel(comparator)
            if isinstance(op, ast.Eq):
                parts.append(f"{left_str} == {right_str}")
            elif isinstance(op, ast.NotEq):
                parts.append(f"{left_str} != {right_str}")
            elif isinstance(op, ast.In):
                parts.append(f"{left_str} in {right_str}")
            elif isinstance(op, ast.NotIn):
                parts.append(f"!({left_str} in {right_str})")
            elif isinstance(op, ast.Gt):
                parts.append(f"{left_str} > {right_str}")
            elif isinstance(op, ast.GtE):
                parts.append(f"{left_str} >= {right_str}")
            elif isinstance(op, ast.Lt):
                parts.append(f"{left_str} < {right_str}")
            elif isinstance(op, ast.LtE):
                parts.append(f"{left_str} <= {right_str}")
            else:  # pragma: no cover - guarded by _legacy_to_cel
                raise SpecError("unsupported comparison")
            left_str = right_str
        return parts[0] if len(parts) == 1 else "(" + " && ".join(parts) + ")"
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.List | ast.Tuple):
        return "[" + ", ".join(_legacy_ast_to_cel(elt) for elt in node.elts) + "]"
    if isinstance(node, ast.Constant):
        if node.value is None:
            return "null"
        if isinstance(node.value, bool):
            return "true" if node.value else "false"
        if isinstance(node.value, str):
            return json.dumps(node.value)
        if isinstance(node.value, int | float):
            return repr(node.value)
    raise SpecError(f"cannot translate {type(node).__name__}")  # pragma: no cover


def _legacy_to_cel(expr: str) -> str:
    """Parse a legacy `and`/`or`/`not` expression and translate it to CEL."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise SpecError(f"invalid expression: {exc.msg}") from exc
    except (MemoryError, RecursionError, ValueError) as exc:
        raise SpecError(f"invalid expression: {str(exc)[:80] or 'too complex'}") from None
    for node in ast.walk(tree):
        if isinstance(node, ast.Expression | ast.BoolOp | ast.UnaryOp | ast.Compare | ast.Load):
            continue
        if isinstance(node, ALLOWED_BOOL + ALLOWED_UNARY + ALLOWED_COMPARE + (ast.Name, ast.List, ast.Tuple)):
            continue
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str | int | float | bool) or node.value is None:
                continue
            raise SpecError(f"unsupported constant: {node.value!r}")
        raise SpecError(f"unsupported syntax: {type(node).__name__}")
    return _legacy_ast_to_cel(tree.body)


def _compile_cel(expr: str) -> tuple[cel.Expression, frozenset[str]]:
    names = _cel_variables(expr)
    env = cel.NewEnv(variables={name: cel.Type.DYN for name in names})
    return env.compile(expr), names


@lru_cache(maxsize=512)
def _compile_when(expr: str) -> tuple[cel.Expression, frozenset[str]]:
    """Compile a CEL (or legacy Python-subset) `when` expression."""
    if not expr or not expr.strip():
        raise SpecError("invalid expression: empty")
    if len(expr) > MAX_WHEN_CHARS:
        raise SpecError(f"invalid expression: longer than {MAX_WHEN_CHARS} characters")
    try:
        return _compile_cel(expr)
    except RuntimeError as cel_exc:
        try:
            translated = _legacy_to_cel(expr)
            return _compile_cel(translated)
        except (SpecError, RuntimeError):
            msg = str(cel_exc).splitlines()[0][:120]
            raise SpecError(f"invalid expression: {msg}") from None


def when_attributes(expr: str) -> set[str]:
    """Attribute names that a `when` expression reads (empty when it does not parse)."""
    try:
        _, names = _compile_when(expr)
        return set(names)
    except SpecError:
        return set()


def _missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def evaluate_when(expr: str, attributes: dict[str, Any]) -> bool:
    """True when the person matches.

    Missing (absent, null, or blank) attributes are omitted from the CEL
    activation so CEL's error-absorbing ``||`` short-circuits cleanly when
    another branch is true, while any required or negated comparison against a
    missing attribute evaluates to an error and fails closed to ``False``.
    """
    compiled, names = _compile_when(expr)
    data = {name: attributes[name] for name in names if not _missing(attributes.get(name))}
    try:
        result = compiled.eval(data=data)
    except (RuntimeError, TypeError):
        return False
    if result.type() == cel.Type.ERROR:
        return False
    return bool(result.plain_value())
