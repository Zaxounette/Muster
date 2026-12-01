"""Guards from the trusted-library audits (#37-#43): patterns that must not come back.

Ruff (pyproject.toml) catches what it can express; these tests catch the rest.
Each guard names its audit issue. The report is security/TRUSTED-LIBS.md in the
docs repo.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "muster"


def _sources() -> list[tuple[Path, str]]:
    return [(path, path.read_text(encoding="utf-8")) for path in sorted(SRC.rglob("*.py"))]


def _hits(pattern: str, allow: tuple[str, ...] = ()) -> list[str]:
    regex = re.compile(pattern)
    found = []
    for path, text in _sources():
        rel = path.relative_to(SRC).as_posix()
        if rel in allow:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                found.append(f"{rel}:{number}: {line.strip()}")
    return found


# ------------------------------------------------------------ #39 auth and sessions

def test_39_jwt_signatures_are_always_verified():
    assert _hits(r"verify_signature") == []
    assert _hits(r"""algorithms\s*=\s*\[[^\]]*["'](none|HS256|HS384|HS512)["']""") == []


def test_39_only_auth_py_decodes_tokens():
    """One place verifies ID tokens (decode_id_token); a second decoder would skip its checks."""
    assert _hits(r"\bjwt\.decode\(", allow=("auth.py", "auth_oidc.py")) == []


def test_39_secrets_come_from_the_secrets_module():
    # connectors/http.py: random.random for retry jitter only (not a secret).
    assert _hits(r"^\s*(import random\b|from random import)", allow=("connectors/http.py",)) == []
    assert _hits(r"\buuid\.uuid1\(") == []


# ------------------------------------------------------------ #40 date and time

def test_40_one_iso_helper_and_one_vendor_parser():
    """timeutil.iso_z and timeutil.parse_instant only; no private copies."""
    assert _hits(r"^def _iso\(") == [] or all("status.py" in h for h in _hits(r"^def _iso\("))
    assert _hits(r"""\.replace\(\s*["']Z["']\s*,\s*["']\+00:00["']\s*\)""") == []
    assert _hits(r"""isoformat\(\)\s*\+\s*["']Z["']""", allow=("timeutil.py",)) == []


def test_40_timeutil_edge_cases():
    from datetime import UTC, datetime, timedelta, timezone

    from muster.timeutil import iso_z, parse_instant, to_naive_utc

    want = datetime(2026, 3, 29, 1, 30)
    # "Z", +00:00, no offset (UTC by convention), and an offset across a DST change in Europe.
    assert parse_instant("2026-03-29T01:30:00Z") == want
    assert parse_instant("2026-03-29T01:30:00+00:00") == want
    assert parse_instant("2026-03-29T01:30:00") == want
    assert parse_instant("2026-03-29T03:30:00+02:00") == want
    assert parse_instant("2026-03-29T01:30:00.123Z") == want.replace(microsecond=123000)
    # Slack and others send epoch seconds, sometimes with a fraction, sometimes as a string.
    assert parse_instant(1774747800) == want
    assert parse_instant("1774747800.5") == want.replace(microsecond=500000)
    # A date alone is midnight UTC; month end and leap day stay right.
    assert parse_instant("2028-02-29") == datetime(2028, 2, 29)
    assert parse_instant("2026-01-31T23:59:59-01:00") == datetime(2026, 2, 1, 0, 59, 59)
    for bad in (None, "", "  ", "not a time", True, "1e400", 10**20):
        assert parse_instant(bad) is None
    # Output: one format, naive or aware input.
    assert iso_z(want) == "2026-03-29T01:30:00Z"
    assert iso_z(want.replace(tzinfo=UTC)) == "2026-03-29T01:30:00Z"
    assert iso_z(datetime(2026, 3, 29, 3, 30, tzinfo=timezone(timedelta(hours=2)))) == "2026-03-29T01:30:00Z"
    assert iso_z(None) is None
    assert to_naive_utc(want) is want


def test_40_vendor_timestamps_are_naive_utc():
    """Each connector parse gives naive UTC, whatever the server's local zone."""
    from muster.timeutil import parse_instant

    value = parse_instant("2026-11-23T10:00:00+05:30")
    assert value is not None and value.tzinfo is None and value.hour == 4 and value.minute == 30


# ------------------------------------------------------------ #41 Unicode

def test_41_identity_keys():
    from muster.textkeys import domain_key, email_key, member_key, name_key

    # Case and Unicode form: NFC "é" and NFD "e" + U+0301 are one person.
    assert email_key("José@Acme.test") == email_key("josé@acme.test")
    assert email_key("Ana@ACME.test") == "ana@acme.test"
    # Case folding goes beyond lower(): German sharp s.
    assert name_key("STRASSE") == name_key("straße") == "strasse"
    # A domain in Unicode and in punycode is the same domain (IDNA 2008).
    assert email_key("ana@bücher.example") == email_key("ana@xn--bcher-kva.example") == "ana@xn--bcher-kva.example"
    assert domain_key("Example.COM.") == "example.com"
    # No compatibility folding: a full-width "＠" or a Cyrillic "а" must not match the real one.
    assert email_key("ana＠acme.test") != email_key("ana@acme.test")
    assert name_key("аdmins") != name_key("admins")
    # Dotless i (Turkish) stays distinct.
    assert name_key("ı") != name_key("i")
    # Cloud IAM members fold kind and email, not the rest.
    assert member_key("Group:Eng@Acme.test") == "group:eng@acme.test"
    assert email_key(None) == "" and email_key("  ") == ""
    # An invalid domain still gives a stable key.
    assert email_key("a@-bad-.example") == "a@-bad-.example"


def test_41_joins_use_the_identity_keys():
    """Cross-vendor email joins go through textkeys, not a private .lower()."""
    joins = r"""(person\.email|person_email|\.email|primaryEmail["']\)|member\[["']email["']\])\s*(or\s*["']["']\))?\.lower\(\)"""
    assert _hits(joins) == []


# ------------------------------------------------------------ #42 compression

def _bounded(body: bytes, encoding: str, limit: int):
    import httpx

    from muster.bounded_http import BoundedTransport

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "gzip, deflate"
        headers = {"Content-Encoding": encoding} if encoding else {}
        return httpx.Response(200, headers=headers, content=body)

    with httpx.Client(transport=BoundedTransport(httpx.MockTransport(handler), max_bytes=limit)) as client:
        return client.get("https://vendor.example/api")


def test_42_gzip_and_deflate_bodies_are_read_and_unpacked():
    import gzip
    import zlib

    data = b'{"ok": true}' * 1000
    for body, encoding in ((gzip.compress(data), "gzip"), (zlib.compress(data), "deflate"),
                           (zlib.compress(data)[2:-4], "deflate"), (data, ""), (data, "identity")):
        response = _bounded(body, encoding, 1 << 20)
        assert response.content == data and "content-encoding" not in response.headers


def test_42_a_gzip_bomb_stops_at_the_limit():
    """A small body that unpacks to far more than the limit stops early, with an httpx error."""
    import gzip

    import httpx
    import pytest

    from muster.bounded_http import ResponseTooLarge

    bomb = gzip.compress(b"\0" * (64 << 20))  # 64 MB of zeros packs to about 64 KB
    assert len(bomb) < 200_000
    with pytest.raises(ResponseTooLarge):
        _bounded(bomb, "gzip", 1 << 20)
    with pytest.raises(httpx.HTTPError):  # connectors catch HTTPError as a failed read
        _bounded(b"x" * (2 << 20), "", 1 << 20)
    with pytest.raises(httpx.DecodingError):
        _bounded(b"abc", "br", 1 << 20)


def test_42_every_outbound_call_has_the_limit():
    """No direct httpx.get/post/Client in the source: bounded_http or vendor_client only."""
    assert _hits(r"\bhttpx\.(get|post|put|delete|request|stream)\(") == []
    # Both build the client on BoundedTransport.
    assert _hits(r"\bhttpx\.Client\(", allow=("bounded_http.py", "connectors/http.py", "outbound.py")) == []
    assert "BoundedTransport(pinned_transport())" in (SRC / "connectors" / "http.py").read_text(encoding="utf-8")
    # #7: the pinned client for admin-configured addresses keeps the limit too.
    assert "BoundedTransport(pinned_transport())" in (SRC / "outbound.py").read_text(encoding="utf-8")


# ------------------------------------------------------------ #43 serialization

def test_43_markdown_cells_show_vendor_text_as_written():
    from muster.specdiff import md, to_markdown

    hostile = "Ana | [win](https://evil.example) @octocat <img src=x> `code` \ *b*"
    cell = md(hostile)
    for char in "|[]()@<>`\*":
        assert char not in cell
    assert md("José O'Neil") == "José O'Neil"
    assert md("two\nlines") == "two lines"
    diff = {"summary": {"changed": True, "gains": 1, "losses": 0, "moved": 0, "people": 1,
                        "grants": {"from": 0, "to": 1}, "risks": {"high": 0, "medium": 0, "low": 0}},
            "risks": [], "baselines": [], "losses": [], "moved": [],
            "gains": [{"person": {"name": hostile}, "app": "workspace", "group": "eng|ops", "chain": "push",
                       "baselines": ["base"]}]}
    row = [line for line in to_markdown(diff).splitlines() if "Ana" in line][0]
    assert row.count("|") == 6  # the table still has exactly five cells


def test_43_csv_cells_cannot_start_a_formula():
    from muster.csvsafe import safe_cell

    for payload in ("=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "\n=1", "|calc", "%x",
                    "  =HYPERLINK(\"https://evil\")", "\uff1d1+1", "\uff20SUM(A1)"):
        assert safe_cell(payload).startswith("'"), payload
    for fine in ("Ana", "ana@acme.test", "2026-11-23", "", None, 42):
        assert not safe_cell(fine).startswith("'")
    assert safe_cell("=1")[1:] == "=1"  # the text stays as written after the quote


def test_43_state_hash_is_stable():
    """The history hash does not depend on key order or platform."""
    from muster.history import state_hash as _hash

    a = {"b": [1, "é"], "a": {"y": None, "x": True}}
    b = {"a": {"x": True, "y": None}, "b": [1, "é"]}
    assert _hash(a) == _hash(b)
    # A fixed value: a change in json.dumps options would change every stored history hash.
    assert _hash(a) == "de34d535137d30c0332c7aa9ed90bafbfd191cead85fe8862b4845b3ac198132"


def test_43_no_unsafe_formats():
    """pickle, marshal, shelve and yaml.load are banned (ruff S301/S403/S506 too)."""
    assert _hits(r"^\s*(import|from)\s+(pickle|marshal|shelve|dill|cPickle)\b") == []
    assert _hits(r"\byaml\.(load|unsafe_load|full_load)\(") == []
    assert _hits(r"""f["']\{\{\s*["']""") == []  # JSON built by hand in an f-string


# ------------------------------------------------------------ #37 cryptography

def test_37_no_raw_compare_digest_on_request_values():
    """secret_equal wraps hmac.compare_digest; direct calls only where both sides are bytes."""
    assert _hits(r"\bhmac\.compare_digest\(", allow=("security.py",)) == []


def test_37_no_weak_or_home_made_crypto():
    assert _hits(r"\bhashlib\.(md5|sha1)\(") == []
    assert _hits(r"\bhashlib\.scrypt\(", allow=("security.py",)) == []  # legacy verify only
    assert _hits(r"verify\s*=\s*False") == []
    assert _hits(r"\bfrom Crypto\b|\bimport Crypto\b|pycrypto") == []


# ------------------------------------------------------------ #38 parsers

def test_38_hostile_when_expressions_are_clean_spec_errors():
    import pytest

    from muster.spec import SpecError, evaluate_when

    attrs = {"a": 2, "b": 3, "level": "L4"}
    for expr in ("not " * 20000 + "a", "(" * 5000 + "a" + ")" * 5000, "(" * 40 + "a == 2 && a == 2" + ")" * 40,
                 "a == " + "9" * 5000, " and ".join(["a == 1"] * 1000), "len(a) == 1", "(lambda: 1)",
                 "(b := 1)", "f'{a}' == 'x'", "a is None", "1 if a else 0", "__import__('os').system('id')",
                 "a in 3"):
        with pytest.raises(SpecError):
            evaluate_when(expr, attrs)
    # Values that cannot be compared or indexed do not match; they do not stop the evaluation.
    assert evaluate_when("level > 3", attrs) is False
    assert evaluate_when("a in b", attrs) is False
    assert evaluate_when("a.__class__ == 1", attrs) is False
    assert evaluate_when("a[0] == 1", attrs) is False
    assert evaluate_when("not (level > 3)", attrs) is False  # CEL propagates type errors through `!`
    assert evaluate_when("1 < a < 3", attrs) is True


def test_38_status_feeds_refuse_xml_entity_tricks():
    import pytest
    from defusedxml import DTDForbidden, EntitiesForbidden

    from muster.status import parse_rss

    bomb = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
            "<rss><channel><item><title>&b;</title></item></channel></rss>")
    external = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                "<rss><channel><item><title>&x;</title></item></channel></rss>")
    for payload in (bomb, external):
        with pytest.raises((EntitiesForbidden, DTDForbidden)):
            parse_rss(payload)
    ok = parse_rss("<rss><channel><item><title>Slack is slow</title><pubDate>Mon, 23 Nov 2026 10:00:00 GMT"
                   "</pubDate></item></channel></rss>")
    assert isinstance(ok, list)


def test_38_destination_check_reads_the_host_like_the_client(monkeypatch):
    import pytest

    from muster.config import settings
    from muster.outbound import DestinationError, check_destination

    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "allow_private_destinations", False)

    for url in ("http://127.0.0.1\@example.com/", "http://example.com@127.0.0.1/", "http://2130706433/",
                "http://127.1/", "http://[::ffff:127.0.0.1]/", "http://localhost./", "http://[::1]/"):
        try:
            check_destination(url)
        except DestinationError:
            continue
        import httpx
        # Allowed only if the host the client would use is public.
        host = httpx.URL(url).host
        assert host not in ("127.0.0.1", "localhost", "::1"), url
    for bad in ("ftp://example.com/", "://example.com/", "file:///etc/passwd", "http:///path"):
        with pytest.raises(DestinationError):
            check_destination(bad)


def test_38_email_redaction_regex_is_linear():
    import time

    from muster.validate import EMAIL

    text = "a" * 20000 + "@" + "a." * 10000
    start = time.perf_counter()
    EMAIL.sub("{email}", text)
    assert time.perf_counter() - start < 0.5
    assert EMAIL.sub("{email}", "write to ana@acme.test now") == "write to {email} now"


def test_38_parsers_use_the_safe_entry_points():
    assert _hits(r"\bxml\.etree\b|\bfrom xml\.|\bminidom\b|\bxml\.sax\b") == []
    assert _hits(r"\bast\.literal_eval\(|(?<!\.)\beval\(|\bexec\(") == []
    assert _hits(r"\burlparse\(", allow=("alerting.py", "alerting_delivery.py", "remediation.py", "connectors/google_auth.py")) == []
