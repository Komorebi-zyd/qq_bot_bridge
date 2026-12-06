"""Media download safety and staging, without real DNS or network requests."""
import asyncio
import socket
import threading
from types import SimpleNamespace

import httpx
import pytest

from bridge import sdk, uploader
from bridge.media_url import validate_media_url


PUBLIC_V4 = '93.184.215.14'
PUBLIC_V6 = '2606:4700::1111'
MIB = 1024 * 1024


class Body(httpx.AsyncByteStream):
    def __init__(self, count, chunk=b'x' * uploader.CHUNK):
        self.count = count
        self.chunk = chunk
        self.reads = 0

    async def __aiter__(self):
        for _ in range(self.count):
            self.reads += 1
            yield self.chunk


def mock_http(monkeypatch, handler):
    requests = []
    real_client = httpx.AsyncClient

    async def respond(request):
        requests.append(request)
        return handler(request)

    def client(**kwargs):
        assert kwargs['trust_env'] is False
        assert kwargs['follow_redirects'] is False
        assert kwargs['limits'].max_keepalive_connections == 0
        assert kwargs['timeout'] > 0
        return real_client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(uploader.httpx, 'AsyncClient', client)
    return requests


def mock_dns(monkeypatch, records=None):
    calls = []
    records = records or {}

    async def getaddrinfo(self, host, port, **kwargs):
        calls.append((host, port))
        assert kwargs == {'type': socket.SOCK_STREAM, 'proto': socket.IPPROTO_TCP}
        return [(socket.AF_INET6 if ':' in ip else socket.AF_INET,
                 socket.SOCK_STREAM, socket.IPPROTO_TCP, '',
                 (ip, port, 0, 0) if ':' in ip else (ip, port)) for ip in records[host]]

    monkeypatch.setattr(asyncio.BaseEventLoop, 'getaddrinfo', getaddrinfo)
    return calls


def test_native_validation_is_syntax_only(monkeypatch):
    calls = mock_dns(monkeypatch)
    assert validate_media_url('http://127.0.0.1:8080/song.mp3') == '127.0.0.1'
    assert validate_media_url('https://[::1]/track') == '::1'
    assert validate_media_url('http://files.example/song', {'FILES.EXAMPLE'}) == 'files.example'
    for bad in ('http://other.example/song', 'https://u:p@files.example/x',
                'http://files.example:99999/x', 'https://files.example/\rsecret',
                'ftp://files.example/x', r'https://files.example\x'):
        with pytest.raises(ValueError, match='HTTP or HTTPS') as err:
            validate_media_url(bad, {'files.example'})
        assert 'secret' not in str(err.value)
    assert calls == []


@pytest.mark.parametrize('host', ['127.0.0.1', '10.0.0.1', '100.64.0.1', '[::1]',
                                  '[::ffff:127.0.0.1]', '[fe80::1]', '224.0.0.1'])
def test_fallback_rejects_non_public_literals_before_network(tmp_path, monkeypatch, host):
    dns = mock_dns(monkeypatch)
    requests = mock_http(monkeypatch, lambda _: pytest.fail('must not make a request'))

    async def scenario():
        with pytest.raises(ValueError, match='must be public'):
            async with uploader.download_media(f'http://{host}/file', tmp_path, MIB):
                pytest.fail('must not yield a file')

    asyncio.run(scenario())
    assert dns == requests == []
    assert not list(tmp_path.iterdir())


def test_fallback_rejects_mixed_dns_answers(tmp_path, monkeypatch):
    dns = mock_dns(monkeypatch, {'files.example': [PUBLIC_V4, '::1']})
    requests = mock_http(monkeypatch, lambda _: pytest.fail('must not make a request'))

    async def scenario():
        with pytest.raises(ValueError, match='must be public'):
            async with uploader.download_media('https://files.example/x', tmp_path, MIB):
                pytest.fail('must not yield a file')

    asyncio.run(scenario())
    assert dns == [('files.example', 443)]
    assert requests == []
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('location,records,allowlist,expected_dns', [
    ('http://127.0.0.1/private', {}, None, []),
    ('https://private.example/path', {'private.example': ['192.168.1.1']}, None,
     [('private.example', 443)]),
    ('https://elsewhere.example/path', {}, {'files.example'}, []),
    ('https://u:p@files.example/x', {}, None, []),
    ('file:///path', {}, None, []),
])
def test_fallback_validates_redirect_before_connecting(tmp_path, monkeypatch, location,
                                                       records, allowlist, expected_dns):
    dns = mock_dns(monkeypatch, {'files.example': [PUBLIC_V4], **records})
    redirect_body = Body(1)
    requests = mock_http(monkeypatch, lambda _: httpx.Response(
        302, headers={'Location': location}, stream=redirect_body))

    async def scenario():
        with pytest.raises(ValueError):
            async with uploader.download_media('http://files.example/start', tmp_path, MIB,
                                               allowed_hosts=allowlist):
                pytest.fail('must not yield a file')

    asyncio.run(scenario())
    assert dns == [('files.example', 80)] + expected_dns
    assert [r.url.host for r in requests] == [PUBLIC_V4]
    assert redirect_body.reads == 0
    assert not list(tmp_path.iterdir())


def test_redirects_resolve_each_hop_and_preserve_host_and_tls_name(tmp_path, monkeypatch):
    dns = mock_dns(monkeypatch, {'files.example': [PUBLIC_V4], 'media.example': [PUBLIC_V6]})

    def respond(request):
        if request.url.path == '/start':
            return httpx.Response(302, headers={'Location': '/relative'})
        if request.url.path == '/relative':
            return httpx.Response(307, headers={'Location': 'https://media.example:8443/f?s=x%2Fy',
                                                'Set-Cookie': 'session=not-forwarded; Domain=files.example'})
        return httpx.Response(200, stream=Body(1, b'ok'))

    requests = mock_http(monkeypatch, respond)

    async def scenario():
        async with uploader.download_media('http://files.example/start', tmp_path, MIB) as path:
            assert path.read_bytes() == b'ok'
        assert not path.exists()

    asyncio.run(scenario())
    assert dns == [('files.example', 80), ('files.example', 80), ('media.example', 8443)]
    assert [r.url.host for r in requests] == [PUBLIC_V4, PUBLIC_V4, PUBLIC_V6]
    assert [r.headers['Host'] for r in requests] == ['files.example', 'files.example', 'media.example:8443']
    assert [r.extensions['sni_hostname'] for r in requests] == ['files.example', 'files.example', 'media.example']
    assert requests[-1].url.raw_path == b'/f?s=x%2Fy'
    assert 'Cookie' not in requests[-1].headers


def test_redirect_loop_has_a_bound(tmp_path, monkeypatch):
    mock_dns(monkeypatch, {'files.example': [PUBLIC_V4]})
    requests = mock_http(monkeypatch, lambda _: httpx.Response(302, headers={'Location': '/start'}))

    async def scenario():
        with pytest.raises(ValueError, match='too many media redirects'):
            async with uploader.download_media('http://files.example/start', tmp_path, MIB):
                pytest.fail('must not yield a file')

    asyncio.run(scenario())
    assert len(requests) == uploader.MAX_REDIRECTS + 1
    assert not list(tmp_path.iterdir())


def test_sdk_streams_larger_than_20_mib_against_shared_cache_budget(tmp_path, monkeypatch):
    mock_dns(monkeypatch, {'files.example': [PUBLIC_V4]})
    body = Body(21 * MIB // uploader.CHUNK)
    cache = tmp_path / 'cache'
    with cache.open('wb') as handle:
        handle.truncate(4 * MIB)
    mock_http(monkeypatch, lambda _: httpx.Response(200, stream=body))
    order = []

    async def scenario():
        store = SimpleNamespace(media_dir=tmp_path, upload_lock=asyncio.Lock(),
                                cfg=SimpleNamespace(max_media=25 * MIB, max_file=20 * MIB,
                                                    media_url_hosts={'files.example'}))
        backend = sdk.OfficialBackend.__new__(sdk.OfficialBackend)
        backend.store, backend.api, backend.http = store, None, None

        def cleanup():
            assert store.upload_lock.locked()
            order.append('cleanup')

        def usage():
            assert store.upload_lock.locked()
            order.append('usage')
            return sum(path.stat().st_size for path in tmp_path.iterdir())

        store.cleanup, store.media_usage = cleanup, usage

        async def native(*args):
            assert not store.upload_lock.locked()
            order.append('native')
            raise uploader.UploadError(400, 850026)

        async def local(api, http, scene, chat, path, kind, filename):
            assert store.upload_lock.locked()
            order.append('upload')
            assert path.parent == tmp_path and path.suffix != '.part'
            assert path.stat().st_size == 21 * MIB
            assert sum(p.stat().st_size for p in tmp_path.iterdir()) == store.cfg.max_media
            return 'file-token'

        monkeypatch.setattr(sdk, 'upload_by_url', native)
        monkeypatch.setattr(sdk, 'upload_local_copy', local)
        assert await backend._upload_media('c2c', 'u', 'http://files.example/media', 4, None, True) == 'file-token'
        assert not store.upload_lock.locked()

    asyncio.run(scenario())
    assert order == ['native', 'cleanup', 'usage', 'upload']
    assert body.reads == body.count
    assert list(tmp_path.iterdir()) == [cache]


@pytest.mark.parametrize('declared,expected_reads', [(None, 2), ('100000', 0)])
def test_oversized_download_cleans_up_and_keeps_other_files(tmp_path, monkeypatch, declared, expected_reads):
    cache = tmp_path / 'cache'
    cache.write_bytes(b'keep')
    body = Body(3)
    headers = {'Content-Length': declared} if declared else {}
    mock_http(monkeypatch, lambda _: httpx.Response(200, headers=headers, stream=body))

    async def scenario():
        with pytest.raises(ValueError, match='disk budget'):
            async with uploader.download_media(f'http://{PUBLIC_V4}/file', tmp_path, uploader.CHUNK):
                pytest.fail('must not yield a file')

    asyncio.run(scenario())
    assert body.reads == expected_reads
    assert list(tmp_path.iterdir()) == [cache]
    assert cache.read_bytes() == b'keep'


def test_cancel_during_disk_write_waits_before_removing_file(tmp_path, monkeypatch):
    mock_http(monkeypatch, lambda _: httpx.Response(200, stream=Body(1)))
    named_temp = uploader.tempfile.NamedTemporaryFile

    async def scenario():
        writing = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        class SlowFile:
            def __init__(self, *args, **kwargs):
                self.handle = named_temp(*args, **kwargs)
                self.name = self.handle.name

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.handle.close()

            def write(self, chunk):
                loop.call_soon_threadsafe(writing.set)
                assert release.wait(5)
                return self.handle.write(chunk)

        monkeypatch.setattr(uploader.tempfile, 'NamedTemporaryFile', SlowFile)

        async def download():
            async with uploader.download_media(f'http://{PUBLIC_V4}/file', tmp_path, MIB):
                pytest.fail('cancelled download must not yield a file')

        task = asyncio.create_task(download())
        try:
            await asyncio.wait_for(writing.wait(), 5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert len(list(tmp_path.iterdir())) == 1
        finally:
            release.set()
            if not task.done():
                task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list(tmp_path.iterdir())

    asyncio.run(scenario())


def test_cancel_after_staging_unlinks_own_transient_file(tmp_path, monkeypatch):
    mock_http(monkeypatch, lambda _: httpx.Response(200, stream=Body(1)))

    async def scenario():
        ready = asyncio.Event()

        async def upload():
            async with uploader.download_media(f'http://{PUBLIC_V4}/file', tmp_path, MIB) as path:
                assert path.is_file()
                ready.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(upload())
        await asyncio.wait_for(ready.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list(tmp_path.iterdir())

    asyncio.run(scenario())
