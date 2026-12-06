"""QQ rich-media upload.

Two reasons this lives outside the SDK helper:

* the SDK collapses a failed upload into a plain ``RuntimeError`` and drops the
  platform ``code``, so 850026 ("download failed") is indistinguishable from
  850019 ("unsupported format") in logs;
* the official docs recommend falling back to a local copy when the platform
  cannot fetch a URL, which needs the download path anyway.
"""
import asyncio
from contextlib import asynccontextmanager
import ipaddress
from pathlib import Path
import socket
import tempfile
from urllib.parse import urljoin, urlsplit

import httpx
from qqbot_agent_sdk.constants import API_BASE
from qqbot_agent_sdk.media_loader import MediaUploader

from .media_url import UNSAFE_URL_CHARS, validate_media_url

UPLOAD_REASONS = {
    850018: 'robot or group is muted',
    850019: 'unsupported media format for this type',
    850026: 'QQ could not download the media URL',
    850027: 'platform timed out fetching the media',
    850031: 'media exceeds the platform size limit',
    10000: 'platform rejected the request parameters',
    40093001: 'platform upload failed and can be retried',
    40093002: 'daily upload quota reached',
}

# Codes where the media itself was rejected, so retrying with our own copy is
# pointless. Everything else (including codes not documented yet) is treated as
# "the platform could not obtain the bytes" and gets one local retry.
NON_RETRYABLE_CODES = frozenset({850018, 850019, 850031})

CHUNK = 65536


class UploadError(Exception):
    """Carries only numeric platform metadata plus a fixed reason string."""

    def __init__(self, status_code=None, bizcode=None):
        self.status_code = status_code if type(status_code) is int else None
        self.bizcode = bizcode if type(bizcode) is int else None
        self.reason = UPLOAD_REASONS.get(self.bizcode)
        if self.reason is None and self.bizcode is not None:
            self.reason = f'platform rejected the upload (code {self.bizcode})'
        self.can_retry_locally = self.bizcode not in NON_RETRYABLE_CODES
        super().__init__(self.reason or 'upload failed')


def _endpoint(scene, chat_id):
    if scene == 'c2c':
        return f'{API_BASE}/v2/users/{chat_id}/files'
    return f'{API_BASE}/v2/groups/{chat_id}/files'


async def _post(api, http, scene, chat_id, body, timeout=30):
    token = await api.ensure_token()
    response = await asyncio.wait_for(http.post(
        _endpoint(scene, chat_id),
        headers={'Authorization': f'QQBot {token}', 'Content-Type': 'application/json'},
        json=body,
    ), timeout)
    if response.status_code >= 400:
        bizcode = None
        try:
            payload = response.json()
        except Exception:
            payload = None
        if isinstance(payload, dict) and type(payload.get('code')) is int:
            bizcode = payload['code']
        raise UploadError(response.status_code, bizcode)
    payload = response.json()
    info = payload.get('file_info') if isinstance(payload, dict) else None
    if not info:
        raise UploadError(response.status_code, None)
    return str(info)


async def upload_by_url(api, http, scene, chat_id, url, file_type, file_name=None):
    """Let the QQ platform fetch the URL, keeping platform error codes."""
    body = {'file_type': file_type, 'url': url, 'srv_send_msg': False}
    if file_name:
        body['file_name'] = file_name
    return await _post(api, http, scene, chat_id, body)


MAX_REDIRECTS = 5
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_IPV6_GLOBAL_UNICAST = ipaddress.IPv6Network('2000::/3')
_IPV6_SPECIAL = ipaddress.IPv6Network('2001::/23')


class _DownloadError(ValueError):
    """Only fixed, safe messages from the fallback downloader."""


def _is_public(address):
    if not address.is_global or address.is_multicast or address.is_reserved:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        # Exclude scoped and transition addresses (including IPv4-mapped and
        # well-known NAT64 addresses), even on Python versions reporting global.
        return (address.scope_id is None and address in _IPV6_GLOBAL_UNICAST
                and address not in _IPV6_SPECIAL and address.sixtofour is None)
    return True


async def _resolve_public_ip(host, port, timeout):
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Resolve once per hop, and refuse any answer set containing non-public
        # addresses. Never let the HTTP transport resolve the original host again.
        answers = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP), timeout)
        addresses = [ipaddress.ip_address(answer[4][0]) for answer in answers]
        if any((answer[0] == socket.AF_INET6 and answer[4][3]) for answer in answers):
            raise _DownloadError('media destination must be public')
    else:
        addresses = [address]
    if not addresses or not all(map(_is_public, addresses)):
        raise _DownloadError('media destination must be public')
    return str(addresses[0])


async def _write_chunk(file, chunk):
    # A cancelled await does not stop a thread that's already writing. Join it
    # before the file can be closed, removed, or another download admitted.
    task = asyncio.create_task(asyncio.to_thread(file.write, chunk))
    try:
        if await asyncio.shield(task) != len(chunk):
            raise _DownloadError('incomplete media disk write')
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


async def _download_to_file(file, url, remaining_bytes, allowed_hosts, timeout):
    # Never use the QQ client: no proxies, credentials, or connections can carry
    # over to these requests. Disable keep-alive so two hostnames sharing an IP
    # can't accidentally reuse a connection established under another TLS name.
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=timeout,
                                 limits=httpx.Limits(max_keepalive_connections=0)) as http:
        for hop in range(MAX_REDIRECTS + 1):
            try:
                host = validate_media_url(url, allowed_hosts)
            except ValueError as exc:
                raise _DownloadError(str(exc)) from None
            logical = httpx.URL(url)
            port = urlsplit(url).port
            if port == 0 or logical.raw_host.decode('ascii') != host:
                raise _DownloadError('invalid media destination')
            if port is None:
                port = 443 if logical.scheme == 'https' else 80
            ip = await _resolve_public_ip(host, port, timeout)
            http.cookies.clear()  # Redirects do not carry cookies between origins.
            async with http.stream(
                'GET', logical.copy_with(host=ip),
                headers={'Host': logical.netloc.decode('ascii'), 'Accept-Encoding': 'identity'},
                extensions={'sni_hostname': host},
            ) as response:
                if response.status_code in _REDIRECT_CODES:
                    if hop == MAX_REDIRECTS:
                        raise _DownloadError('too many media redirects')
                    location = response.headers.get('location')
                    if not location or UNSAFE_URL_CHARS.search(location):
                        raise _DownloadError('invalid media redirect')
                    url = urljoin(url, location)
                    continue
                if not response.is_success:
                    raise _DownloadError('media server returned an error')
                # Avoid automatic decompression (and unbounded allocation before
                # the disk budget can be enforced). The request asks for identity.
                if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise _DownloadError('unsupported media content encoding')
                declared = response.headers.get('content-length')
                if declared is not None and int(declared) > remaining_bytes:
                    raise _DownloadError('media exceeds the available disk budget')
                size = 0
                async for chunk in response.aiter_raw(CHUNK):
                    size += len(chunk)
                    if size > remaining_bytes:
                        raise _DownloadError('media exceeds the available disk budget')
                    await _write_chunk(file, chunk)
                if not size:
                    raise _DownloadError('empty media body')
                return


@asynccontextmanager
async def download_media(url, media_dir, remaining_bytes, *, allowed_hosts=None, timeout=60):
    """Yield a staged Path; caller holds the shared disk admission lock throughout."""
    if remaining_bytes <= 0:
        raise _DownloadError('media disk budget exhausted')
    path = None
    try:
        try:
            # Counted by media_usage, but not a cache ID or a REST upload .part.
            with tempfile.NamedTemporaryFile(dir=media_dir, prefix='.url-fallback-',
                                             suffix='.tmp', buffering=0, delete=False) as file:
                path = Path(file.name)
                await _download_to_file(file, url, remaining_bytes, allowed_hosts, timeout)
        except _DownloadError:
            raise
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            # Transport and parser exceptions may include the signed URL or path.
            raise ValueError('could not download the media') from None
        yield path
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


async def upload_local_copy(api, http, scene, chat_id, path, file_type, file_name):
    """Upload an already staged file through the SDK's chunked path."""
    uploader = MediaUploader(api, http, log_tag='QQBridge')
    return await uploader.upload(scene, chat_id, str(path), file_type, file_name)
