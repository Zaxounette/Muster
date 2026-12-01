"""Outbound HTTP with a response size limit, compressed or not (audit #42).

httpx (the trusted client) unpacks gzip and deflate bodies as it reads them,
with no limit on the unpacked size: a small "gzip bomb" from a broken or
hostile endpoint (a vendor API, a webhook receiver, a status feed, an
identity provider) could use all the memory. ``BoundedTransport`` reads each
body through the standard library's ``zlib`` with ``max_length``, so it
stops at ``MAX_RESPONSE_BYTES`` of unpacked data and raises
``ResponseTooLarge`` (an ``httpx.HTTPError``, so callers that already handle
a failed read handle this too).

It asks only for the encodings it can bound (gzip, deflate). The image has no
brotli or zstandard package, so httpx could not unpack those anyway.

Use ``BoundedTransport`` in an ``httpx.Client``, or the ``get`` / ``post``
helpers in place of ``httpx.get`` / ``httpx.post``.
"""

from __future__ import annotations

import zlib
from collections.abc import Iterable
from typing import Any

import httpx

# Larger than any page a connector reads (Okta and Google pages are a few MB).
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
ACCEPT_ENCODING = "gzip, deflate"


class ResponseTooLarge(httpx.DecodingError):
    """A response body (after unpacking) is larger than the limit."""


class BoundedTransport(httpx.BaseTransport):
    """Reads the whole body with a size limit and returns it unpacked (Content-Encoding removed)."""

    def __init__(self, inner: httpx.BaseTransport | None = None, *, max_bytes: int = MAX_RESPONSE_BYTES) -> None:
        self.inner = inner or httpx.HTTPTransport()
        self.max_bytes = max_bytes

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["Accept-Encoding"] = ACCEPT_ENCODING
        response = self.inner.handle_request(request)
        encoding = response.headers.get("content-encoding", "").strip().lower()
        try:
            body = read_bounded(_chunks(response), encoding, self.max_bytes, request)
        finally:
            response.close()
        headers = [(key, value) for key, value in response.headers.raw
                   if key.lower() not in (b"content-encoding", b"content-length")]
        return httpx.Response(response.status_code, headers=headers, content=body, request=request,
                              extensions=response.extensions)

    def close(self) -> None:
        self.inner.close()


def _chunks(response: httpx.Response) -> Iterable[bytes]:
    stream = response.stream
    if isinstance(stream, httpx.SyncByteStream):
        yield from stream
    else:  # an in-memory body (tests, MockTransport)
        yield response.read()


def read_bounded(chunks: Iterable[bytes], encoding: str, limit: int, request: httpx.Request | None = None) -> bytes:
    """The body, unpacked; ResponseTooLarge past ``limit`` bytes (packed or unpacked)."""
    if encoding in ("", "identity"):
        out = bytearray()
        for chunk in chunks:
            out += chunk
            _check(len(out), limit, request)
        return bytes(out)
    if encoding in ("gzip", "x-gzip"):
        return _inflate(chunks, zlib.MAX_WBITS | 16, limit, request)
    if encoding == "deflate":
        return _inflate_deflate(chunks, limit, request)
    raise httpx.DecodingError(f"unsupported Content-Encoding: {encoding}", request=request)


def _decompress_into(decoder: Any, chunk: bytes, out: bytearray, limit: int, request: httpx.Request | None) -> None:
    data = chunk
    while data:
        # max_length bounds the output of one call; the rest of the input waits in unconsumed_tail.
        out += decoder.decompress(data, limit - len(out) + 1)
        _check(len(out), limit, request)
        data = decoder.unconsumed_tail


def _inflate_deflate(chunks: Iterable[bytes], limit: int, request: httpx.Request | None) -> bytes:
    """Stream-decompress RFC 9110 zlib-wrapped or raw deflate without buffering the full body."""
    it = iter(chunks)
    head = bytearray()
    for chunk in it:
        if not chunk:
            continue
        head += chunk
        _check(len(head), limit, request)
        if len(head) >= 2:
            break
    if not head:
        return b""
    first = bytes(head)
    out = bytearray()
    decoder = zlib.decompressobj(zlib.MAX_WBITS)
    try:
        _decompress_into(decoder, first, out, limit, request)
    except zlib.error:
        out = bytearray()
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        _decompress_into(decoder, first, out, limit, request)
    packed = len(first)
    for chunk in it:
        packed += len(chunk)
        _check(packed, limit, request)
        _decompress_into(decoder, chunk, out, limit, request)
    out += decoder.flush()
    _check(len(out), limit, request)
    return bytes(out)


def _inflate(chunks: Iterable[bytes], wbits: int, limit: int, request: httpx.Request | None) -> bytes:
    decoder = zlib.decompressobj(wbits)
    out = bytearray()
    packed = 0
    for chunk in chunks:
        packed += len(chunk)
        _check(packed, limit, request)
        _decompress_into(decoder, chunk, out, limit, request)
    out += decoder.flush()
    _check(len(out), limit, request)
    return bytes(out)


def _check(size: int, limit: int, request: httpx.Request | None) -> None:
    if size > limit:
        raise ResponseTooLarge(f"the response is larger than {limit} bytes", request=request)


def client(**kwargs: Any) -> httpx.Client:
    """An httpx.Client with the size limit."""
    return httpx.Client(transport=BoundedTransport(), **kwargs)


def get(url: str, **kwargs: Any) -> httpx.Response:
    """httpx.get with the size limit."""
    with client(timeout=kwargs.pop("timeout", 10.0), follow_redirects=kwargs.pop("follow_redirects", False)) as c:
        return c.get(url, **kwargs)


def post(url: str, **kwargs: Any) -> httpx.Response:
    """httpx.post with the size limit."""
    with client(timeout=kwargs.pop("timeout", 10.0), follow_redirects=kwargs.pop("follow_redirects", False)) as c:
        return c.post(url, **kwargs)
