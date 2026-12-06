"""Transfers through the broker's admin routes (ADR 0069): inputs go up through broker-signed PUT URLs and results
come down through broker-signed GET URLs, so the maintainer's PC needs the admin token and no AWS login. Standard
library only, like the rest of fleet-enqueue's HTTP path. Requests go through enqueue._open (redirects are never
followed; tests replace it). The admin token goes only to the broker, never to storage. Messages never hold a token
or a URL: a signed URL is a credential for its lifetime."""

import http.client
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path

from . import enqueue as _http
from . import s3
from .enqueue import UploadFailed
from .limits import MAX_TRANSFER_ITEMS

UPLOAD_CHUNK = (
    MAX_TRANSFER_ITEMS  # files per URL request; each chunk's URLs are asked for just before use
)
MAX_ANSWER_BYTES = 1_000_000  # 100 signed URLs are about 150 KB
PUT_TIMEOUT = 600  # seconds for one clip of up to 200 MB
# S3 checks a signed URL when a request starts, so a URL is asked for again once it is older than its lifetime less
# a minute (the request that starts at that age may take a minute of the broker's answer or an earlier transfer).
RESIGN_AFTER = s3.PUT_SECONDS - 60  # 240: upload URLs live 300 s
RESIGN_GET_AFTER = s3.GET_SECONDS - 60  # 540: result URLs live 600 s
_clock = time.monotonic  # tests replace it


def expiring(signed_at: float, after: float, n: int = 1) -> bool:
    """True when a URL signed at `signed_at` is older than `after` seconds at its n-th use in a batch, so the
    batch should ask again. n == 0 is never expiring: the first use comes right after the ask, and a slow ask
    must not be answered with another ask for ever. One rule for uploads and downloads."""
    return n > 0 and _clock() - signed_at > after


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
        # Content-Type is not signed, so any value passes; urllib would send form-urlencoded.
        req = urllib.request.Request(
            url,
            data=handle,
            method="PUT",
            headers={
                "Content-Type": "application/octet-stream",
                **headers,
                "Content-Length": str(size),
            },
        )
        try:
            with _http._open(req, timeout=PUT_TIMEOUT) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except (urllib.error.URLError, ConnectionError, TimeoutError, ssl.SSLError) as e:
            # SSLError and a reset during the body are not wrapped by urllib; their text may quote the URL.
            raise UploadFailed(f"PUT: storage did not answer ({type(e).__name__})") from None
        except ValueError:  # InvalidURL and bad headers quote the signed URL
            raise UploadFailed("PUT: the signed URL or its headers were malformed") from None
        except http.client.HTTPException:
            raise UploadFailed("PUT: storage sent an answer that is not HTTP") from None


def upload_via_broker(
    base_url: str, token: str, data_class: str, files: list, allow_http: bool = False
) -> tuple[int, int]:
    """Each file at inputs/<data class>/<sha256> through broker-signed PUT URLs, UPLOAD_CHUNK per request; each
    chunk's URLs are asked for just before its uploads (they last s3.PUT_SECONDS, 300 s). S3 checks a URL when
    its PUT starts, so when the next file's URL is more than RESIGN_AFTER (240 s) old, the files not yet uploaded
    are asked for again in a new request (never the ones already uploaded, so a footage re-sign cannot delete
    them); the first file of a request is always used (`expiring`). An item the broker answers
    {"present": true} (a fresh footage input) is not uploaded; a PUT answered 412 (If-None-Match: the object is
    there) is the same. Both count as already there. Any other failure raises UploadFailed or TransferError: the
    caller registers no job. Returns (uploaded, already there)."""
    uploaded = already = 0
    size = UPLOAD_CHUNK
    for start in range(0, len(files), size):
        remaining = files[start : start + size]
        while remaining:
            # Ask for the URLs of what is left only: a file already uploaded is never asked for again, so a
            # footage re-sign cannot delete it. A stale footage input not yet uploaded is deleted and signed
            # anew by the broker; a fresh one comes back present.
            signed_at = _clock()
            asked = {
                "data_class": data_class,
                "items": [{"sha256": f.sha256, "size": f.path.stat().st_size} for f in remaining],
            }
            answer = request_json(base_url, token, "/inputs/upload-urls", asked, allow_http)
            items = answer.get("items") if isinstance(answer, dict) else None
            if not isinstance(items, list) or [
                i.get("sha256") if isinstance(i, dict) else None for i in items
            ] != [f.sha256 for f in remaining]:
                raise UploadFailed("the broker's upload URLs do not match the files asked for")
            for n, (f, item) in enumerate(zip(remaining, items, strict=True)):
                if item.get("present") is True:
                    already += 1
                    continue
                if expiring(signed_at, RESIGN_AFTER, n):
                    remaining = remaining[
                        n:
                    ]  # this one and the rest: their URLs are about to expire
                    break
                status = put_file(str(item.get("url", "")), dict(item.get("headers") or {}), f.path)
                if status == 412:
                    already += 1
                elif 200 <= status < 300:
                    uploaded += 1
                else:
                    hint = " (the file's bytes do not match its sha256)" if status == 400 else ""
                    raise UploadFailed(f"PUT file {f.position}: HTTP {status}{hint}")
            else:
                remaining = []
    return uploaded, already


def job_states(
    base_url: str, token: str, job_ids: list[str], *, sign: bool, allow_http: bool = False
) -> list[dict]:
    """POST /results/download-urls in chunks of MAX_TRANSFER_ITEMS; one dict per id, in the given order:
    job_id, state (queued, leased, done, dead, cancelled or unknown), attempts, and url for a done job when
    `sign` is true."""
    out: list[dict] = []
    for start in range(0, len(job_ids), MAX_TRANSFER_ITEMS):
        part = job_ids[start : start + MAX_TRANSFER_ITEMS]
        answer = request_json(
            base_url, token, "/results/download-urls", {"job_ids": part, "sign": sign}, allow_http
        )
        jobs = answer.get("jobs") if isinstance(answer, dict) else None
        if (
            not isinstance(jobs, list)
            or [j.get("job_id") if isinstance(j, dict) else None for j in jobs] != part
        ):
            raise TransferError("the broker's answer does not match the jobs asked for")
        out.extend(jobs)
    return out


def download(url: str, limit: int) -> bytes:
    """GET a signed result URL; at most `limit` bytes (the caller passes its cap + 1). No token. Messages never
    hold the URL."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise TransferError("the broker sent a result URL that is not https")
    req = urllib.request.Request(url, method="GET")
    try:
        with _http._open(req, timeout=60) as r:
            raw = r.read(limit)
            declared = (getattr(r, "headers", None) or {}).get("Content-Length", "")
    except urllib.error.HTTPError as e:
        raise TransferError(f"GET a result: HTTP {e.code}") from None
    except (urllib.error.URLError, ConnectionError, TimeoutError, ssl.SSLError) as e:
        raise TransferError(f"GET a result: storage did not answer ({type(e).__name__})") from None
    except ValueError:  # urllib's "unknown url type: <url>" and bad headers quote the signed URL
        raise TransferError("GET a result: the signed URL was malformed") from None
    except http.client.IncompleteRead:
        raise TransferError("GET a result: the answer was cut short") from None
    except http.client.InvalidURL:  # an HTTPException, not a ValueError; its text quotes the URL
        raise TransferError("GET a result: the signed URL was malformed") from None
    except http.client.HTTPException:
        raise TransferError("GET a result: storage sent an answer that is not HTTP") from None
    # read() returns what arrived when the connection closes early: compare with the declared length.
    if str(declared).isdigit() and len(raw) < min(int(declared), limit):
        raise TransferError("GET a result: the answer was cut short")
    return raw


def broker_from_env(env: Mapping[str, str]) -> tuple[str, str, bool]:
    """(broker URL, admin token, allow_http) from FLEET_BROKER_URL, FLEET_ADMIN_TOKEN and FLEET_ALLOW_HTTP, with
    fleet-enqueue's checks (enqueue.admin_env, the one copy). ValueError messages never hold the token."""
    token, base_url, allow_http = _http.admin_env(dict(env))
    return base_url, token, allow_http
