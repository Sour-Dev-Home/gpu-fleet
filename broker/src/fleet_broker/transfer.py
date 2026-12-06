"""Transfers through the broker's admin routes (ADR 0069): inputs go up through broker-signed PUT URLs and results
come down through broker-signed GET URLs, so the maintainer's PC needs the admin token and no AWS login. Standard
library only, like the rest of fleet-enqueue's HTTP path. Requests go through enqueue._open (redirects are never
followed; tests replace it). The admin token goes only to the broker, never to storage. Messages never hold a token
or a URL: a signed URL is a credential for its lifetime."""

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import enqueue as _http
from .enqueue import UploadFailed
from .limits import MAX_TRANSFER_ITEMS

UPLOAD_CHUNK = (
    MAX_TRANSFER_ITEMS  # files per URL request; each chunk's URLs are asked for just before use
)
MAX_ANSWER_BYTES = 1_000_000  # 100 signed URLs are about 150 KB
PUT_TIMEOUT = 600  # seconds for one clip of up to 200 MB


class TransferError(Exception):
    """The broker or storage refused or did not answer. The message is safe to print."""


def _code(e: urllib.error.HTTPError) -> str:
    """The broker's error code ("item_count", ...), if its answer has one."""
    try:
        doc = json.loads(e.read(4096) or b"{}")
    except (ValueError, OSError):
        return ""
    code = doc.get("code") if isinstance(doc, dict) else None
    ok = isinstance(code, str) and code.isascii() and code.replace("_", "").isalnum()
    return code if ok else ""


def _message(path: str, status: int, code: str) -> str:
    if status == 0:
        return f"POST {path}: the broker did not answer ({_http.MAX_ATTEMPTS} tries)"
    if status == 401:
        return (
            "the broker refused the admin token (HTTP 401): is FLEET_ADMIN_TOKEN the current one?"
        )
    if code == "presigned_urls_disabled":
        return f"POST {path}: this broker signs no URLs (it runs without S3)"
    return f"POST {path}: HTTP {status}" + (f" ({code})" if code else "")


def request_json(
    base_url: str, token: str, path: str, body: dict, allow_http: bool = False
) -> dict:
    """POST a JSON body to an admin route and return its JSON answer. Connection errors, 429 and 503 are
    retried with backoff (Retry-After honoured), like POST /jobs; anything else raises TransferError."""
    _http.check_url(base_url, allow_http)
    data = json.dumps(body).encode()
    status, code = 0, ""
    for attempt in range(1, _http.MAX_ATTEMPTS + 1):
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}{path}",
            data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        retry_after = None
        try:
            with _http._open(req, timeout=30) as r:
                return json.loads(r.read(MAX_ANSWER_BYTES))
        except urllib.error.HTTPError as e:
            status, code = e.code, _code(e)
            retry_after = _http.parse_retry_after((e.headers or {}).get("Retry-After", "") or "")
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            status, code = 0, ""
        except ValueError:
            # An invalid header would put the token in a traceback; a non-JSON answer is the same failure.
            raise TransferError(f"POST {path}: the request or its answer was malformed") from None
        if status not in (0, 429, 503):
            break
        if attempt < _http.MAX_ATTEMPTS:
            _http._sleep(_http.backoff(attempt, retry_after))
    raise TransferError(_message(path, status, code))


def put_file(url: str, headers: dict, path: Path) -> int:
    """PUT the file to a signed URL with exactly the signed headers and its length; the HTTP status. No token."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise UploadFailed("the broker sent an upload URL that is not https")
    size = path.stat().st_size
    with path.open("rb") as handle:
        req = urllib.request.Request(
            url, data=handle, method="PUT", headers={**headers, "Content-Length": str(size)}
        )
        try:
            with _http._open(req, timeout=PUT_TIMEOUT) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            raise UploadFailed(f"PUT: storage did not answer ({type(e).__name__})") from None


def upload_via_broker(
    base_url: str, token: str, data_class: str, files: list, allow_http: bool = False
) -> tuple[int, int]:
    """Each file at inputs/<data class>/<sha256> through broker-signed PUT URLs, UPLOAD_CHUNK per request; each
    chunk's URLs are asked for just before its uploads (they last 300 s). An item the broker answers
    {"present": true} (a fresh footage input) is not uploaded; a PUT answered 412 (If-None-Match: the object is
    there) is the same. Both count as already there. Any other failure raises UploadFailed or TransferError: the
    caller registers no job. Returns (uploaded, already there)."""
    uploaded = already = 0
    size = UPLOAD_CHUNK
    for start in range(0, len(files), size):
        part = files[start : start + size]
        asked = {
            "data_class": data_class,
            "items": [{"sha256": f.sha256, "size": f.path.stat().st_size} for f in part],
        }
        answer = request_json(base_url, token, "/inputs/upload-urls", asked, allow_http)
        items = answer.get("items") if isinstance(answer, dict) else None
        if not isinstance(items, list) or [
            i.get("sha256") if isinstance(i, dict) else None for i in items
        ] != [f.sha256 for f in part]:
            raise UploadFailed("the broker's upload URLs do not match the files asked for")
        for f, item in zip(part, items, strict=True):
            if item.get("present") is True:
                already += 1
                continue
            status = put_file(str(item.get("url", "")), dict(item.get("headers") or {}), f.path)
            if status == 412:
                already += 1
            elif 200 <= status < 300:
                uploaded += 1
            else:
                hint = " (the file's bytes do not match its sha256)" if status == 400 else ""
                raise UploadFailed(f"PUT file {f.position}: HTTP {status}{hint}")
    return uploaded, already
