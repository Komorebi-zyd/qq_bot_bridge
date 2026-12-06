"""Upgrade contract tests: offline only, including legacy schemas and SDK fakes."""
import asyncio
import json
import socket
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from bridge.core import Settings, Store, create_app, iso
from bridge.media_url import validate_media_url
from test_bridge import Fake, TOKEN, AUTH, terminal, offline_only


@pytest.mark.parametrize('url',[
    'ftp://example.com/a','https://user:secret@example.com/a',
    'https://example.com/a\n','not-a-url','','https://'])
def test_url_syntax(url):
    with pytest.raises(ValueError) as error:
        validate_media_url(url)
    if url:
        assert url not in str(error.value)


@pytest.mark.parametrize('url',[
    'https://127.0.0.1/a','https://localhost/a','https://example.com:8443/a',
    'http://example.com/a','https://169.254.169.254/a','https://[::1]/a'])
def test_url_accepted_as_platform_requires(url):
    # The QQ platform fetches the media, so the bridge does not add its own
    # address filtering on top of the platform's rules.
    assert validate_media_url(url)


def test_signed_cdn_url_and_allowlist():
    url='https://multimedia.nt.qq.com.cn/download?appid=1&fileid=a&rkey=secret%2Bkey'
    assert validate_media_url(url)=='multimedia.nt.qq.com.cn'
    assert validate_media_url(url,{'multimedia.nt.qq.com.cn'})
    with pytest.raises(ValueError): validate_media_url(url,{'qq.com'})


def test_config_defaults_and_ignored_legacy_limits(monkeypatch):
    for name in ('BRIDGE_MAX_REQUEST_BYTES','BRIDGE_MAX_MEDIA_BYTES','BRIDGE_MEDIA_TTL_SECONDS'):
        monkeypatch.delenv(name,raising=False)
    for scene in ('C2C','GROUP','GUILD','DM'):
        monkeypatch.setenv(f'BRIDGE_REPLY_WINDOW_{scene}','obsolete-invalid')
        monkeypatch.setenv(f'BRIDGE_MAX_REPLIES_{scene}','obsolete-invalid')
    for name in ('BRIDGE_MAX_REPLIES_PER_MESSAGE','BRIDGE_SEND_INTERVAL_SECONDS','BRIDGE_MAX_FILE_BYTES'):
        monkeypatch.setenv(name,'obsolete-invalid')
    monkeypatch.setenv('BRIDGE_PROACTIVE_SESSIONS',' c2c:known, ,group:g ')
    monkeypatch.setenv('BRIDGE_PROACTIVE_DENY',' c2c:blocked, ')
    monkeypatch.setenv('BRIDGE_MEDIA_URL_HOSTS',' CDN.QQ.COM, ')
    cfg=Settings()
    for field in ('max_file','windows','send_interval','max_replies','reply_limits'):
        assert not hasattr(cfg,field)
    assert cfg.max_request==21*1024*1024
    assert cfg.max_media==256*1024*1024
    assert cfg.media_ttl==86400
    assert cfg.authorized=={'c2c:known','group:g'}
    assert cfg.proactive_deny=={'c2c:blocked'}
    assert cfg.media_url_hosts=={'cdn.qq.com'}


RETIRED_REPLY_FIELDS={'can_reply','replies_remaining','reply_deadline','reply_remaining_seconds'}


def test_profiles_history_and_qq_capabilities(tmp_path):
    cfg=Settings(data=tmp_path,token=TOKEN,max_request=21*1024*1024,max_media=256*1024*1024,media_ttl=86400)
    app=create_app(cfg,Fake())
    with TestClient(app,headers=AUTH) as c:
        store=app.state.store
        first=store.observe(dict(message_id='1',scene='c2c',chat_id='u',user_id='u',timestamp=iso(),sender={'username':'first','avatar':'https://cdn.qq.com/a','token':'secret'}))
        store.observe(dict(message_id='2',scene='c2c',chat_id='u',user_id='u',timestamp=iso(),sender={'username':'latest'}))
        msg=c.get('/v1/messages').json()['items'][0]
        assert msg['sender']['username']=='first' and msg['sender_profile']['username']=='latest'
        assert msg['sender_profile']['qq_number'] is None and 'token' not in str(msg)
        assert msg['sender']['name_source']=='official_event'
        assert msg['proactive_allowed'] and RETIRED_REPLY_FIELDS.isdisjoint(msg)
        assert c.get('/v1/profiles?scene=c2c&chat_id=u').json()['items'][0]['username']=='latest'
        assert c.get('/v1/profiles/c2c/u/u').json()['qq_number'] is None
        assert c.get('/v1/profiles/c2c/u/missing').status_code==404
        for n in range(6):
            assert c.post('/v1/messages/send',json=dict(idempotency_key=str(n),reply_to=first,text='hello')).status_code==202
            assert terminal(c,str(n))['status']=='sent'
            assert c.get('/v1/sends/'+str(n)).json()['msg_seq']==n+1
        inbound=c.get('/v1/messages').json()
        assert len(inbound['items'])==2
        history=c.get('/v1/sessions/c2c/u/history').json()
        assert [x['direction'] for x in history['items']]==['in','in']+['out']*6
        assert all(x['delivered'] and 'seq' not in x for x in history['items'][2:])
        assert len(c.get('/v1/sessions/c2c/u/history?direction=out').json()['items'])==6
        caps=c.get('/v1/capabilities').json()
        assert caps['reply_policy']=='qq'
        assert caps['limits']=={'max_request_bytes':21*1024*1024,'max_media_bytes':256*1024*1024,
                                'media_ttl_seconds':86400}
        assert set(caps['scenes'])=={'c2c','group','guild','dm'}
        for scene,details in caps['scenes'].items():
            rich=scene in ('c2c','group')
            assert details=={'text':True,'markdown':rich,'media_kinds':['image','video','voice','file'] if rich else []}
        assert set(caps['media_url']['schemes'])=={'http','https'}
        assert c.get('/v1/status').json()['proactive'] is True


def test_legacy_database_idempotent_migration(tmp_path):
    db=sqlite3.connect(tmp_path/'bridge.sqlite3')
    db.executescript('CREATE TABLE messages(seq INTEGER PRIMARY KEY AUTOINCREMENT,message_id TEXT,scene TEXT,chat_id TEXT,payload TEXT,acked INTEGER DEFAULT 0,UNIQUE(scene,chat_id,message_id)); CREATE TABLE sends(key TEXT PRIMARY KEY,fingerprint TEXT,payload TEXT,status TEXT,created_at TEXT,updated_at TEXT,error TEXT,result TEXT);')
    timestamp=iso(time.time()-1000)
    payload=dict(message_id='legacy',scene='c2c',chat_id='u',user_id='u',timestamp=timestamp,received_at=iso(),reply_deadline=iso(time.time()-1))
    db.execute('INSERT INTO messages VALUES(42,?,?,?,?,1)',('legacy','c2c','u',json.dumps(payload)))
    body=dict(idempotency_key='old-send',reply_to=42,text='old',media_id=None,media_kind=None,markdown=False,scene=None,chat_id=None)
    db.execute('INSERT INTO sends VALUES(?,?,?,?,?,?,?,?)',('old-send','old-fingerprint',json.dumps(body),'sent',iso(),iso(),None,'{"id":"old-out"}'))
    db.commit(); db.close()
    cfg=Settings(data=tmp_path,token=TOKEN)
    for _ in range(2):
        store=Store(cfg)
        assert store.message(42)['acked']
        assert RETIRED_REPLY_FIELDS.isdisjoint(store.message(42))
        assert store.reply_count(42)==1
        assert len(store.db.execute('PRAGMA table_info(sends)').fetchall())==8
        assert len(store.session_history('c2c','u',0,50,'all')['items'])==2
        store.db.close()
    app=create_app(cfg,Fake())
    with TestClient(app,headers=AUTH) as c:
        assert c.post('/v1/messages/send',json=body).status_code==202
        assert c.post('/v1/messages/send',json=dict(idempotency_key='new-send',reply_to=42,text='new')).status_code==202
        assert terminal(c,'new-send')['msg_seq']==2
        for detail in ('full','lite'):
            msg=c.get(f'/v1/messages?after=41&detail={detail}').json()['items'][0]
            assert msg['seq']==42 and RETIRED_REPLY_FIELDS.isdisjoint(msg)
            inbound=c.get(f'/v1/sessions/c2c/u/history?direction=in&detail={detail}').json()['items'][0]
            assert inbound['seq']==42 and RETIRED_REPLY_FIELDS.isdisjoint(inbound)


def test_url_enqueue_then_sdk_recheck_native_upload(tmp_path,monkeypatch):
    import bridge.core as core
    import bridge.sdk as sdk
    from bridge.media_url import validate_public_media_url as validate_url
    calls=[]
    async def validate(url,allowed):
        calls.append(('validate',url))
        return await validate_url(url,allowed)
    monkeypatch.setattr(core,'validate_public_media_url',validate)
    monkeypatch.setattr(sdk,'validate_public_media_url',validate)
    async def upload(api,http,scene,chat,source,file_type,file_name=None):
        calls.append(('upload',source)); assert file_name=='x.png'; return 'token'
    monkeypatch.setattr(sdk,'upload_by_url',upload)
    cfg=Settings(data=tmp_path,token=TOKEN,authorized={'c2c:u'},media_url_hosts={'cdn.qq.com'})
    store=Store(cfg); backend=sdk.OfficialBackend(store)
    backend.run=Fake().run; backend.connected=backend.api_ready=True
    class API:
        async def post_c2c_message(self,chat,msg):
            calls.append(('send',msg.msg_seq)); return {'id':'out'}
    backend.api=API()
    app=create_app(cfg,backend)
    with TestClient(app,headers=AUTH) as c:
        body=dict(idempotency_key='url',scene='c2c',chat_id='u',media_url='http://cdn.qq.com/a?rkey=secret',media_kind='image',filename='x.png')
        assert c.post('/v1/messages/send',json=body).status_code==202
        assert terminal(c,'url')['status']=='sent'
        assert [x[0] for x in calls]==['validate','validate','upload','send']
        history=c.get('/v1/sessions/c2c/u/history').json()
        assert 'rkey' not in str(history)
        bad=c.post('/v1/messages/send',json={**body,'idempotency_key':'bad','media_url':'https://user:secret@cdn.qq.com/a'})
        assert bad.status_code==422 and 'secret' not in bad.text
        blocked=c.post('/v1/messages/send',json={**body,'idempotency_key':'blocked','media_url':'http://other.example/a'})
        assert blocked.status_code==422
        assert [call for call in calls if call[0]=='upload']==[('upload',body['media_url'])]
    store.db.close()


def test_upload_failure_is_definite_and_safe(tmp_path,monkeypatch):
    from bridge.sdk import OfficialBackend
    from qqbot_agent_sdk.media_loader import MediaUploader
    cfg=Settings(data=tmp_path,token=TOKEN,authorized={'c2c:u'})
    store=Store(cfg); backend=OfficialBackend(store)
    backend.run=Fake().run; backend.connected=backend.api_ready=True
    async def upload(*args,**kw): raise RuntimeError('QQ Bot API error [500] code=123 secret signed-url')
    monkeypatch.setattr(MediaUploader,'upload',upload)
    app=create_app(cfg,backend)
    with TestClient(app,headers=AUTH) as c:
        mid=c.post('/v1/media',files={'file':('x.png',b'fake')}).json()['media_id']
        c.post('/v1/messages/send',json=dict(idempotency_key='upload',scene='c2c',chat_id='u',media_id=mid,media_kind='image'))
        result=terminal(c,'upload')
        assert result['status']=='failed' and result['stage']=='upload'
        assert result['error_details']=={'status_code':500,'bizcode':123}
        assert 'secret' not in str(result)
        assert not c.get('/v1/sessions/c2c/u/history').json()['items'][0]['delivered']
    store.db.close()


def test_old_reply_stays_queued_until_gateway_and_api_ready(tmp_path,monkeypatch):
    import bridge.core as core
    clock=[time.time()]
    monkeypatch.setattr(core.time,'time',lambda:clock[0])
    fake=Fake(); fake.connected=fake.api_ready=False
    app=create_app(Settings(data=tmp_path,token=TOKEN),fake)
    with TestClient(app,headers=AUTH) as c:
        seq=app.state.store.observe(dict(message_id='x',scene='group',chat_id='g',timestamp=iso(clock[0])))
        assert c.post('/v1/messages/send',json=dict(idempotency_key='offline',reply_to=seq,text='x')).status_code==202
        clock[0]+=86400
        for connected,api_ready in ((False,True),(True,False)):
            fake.connected,fake.api_ready=connected,api_ready
            time.sleep(.2)  # Let the offline worker poll with only one gate open.
            assert c.get('/v1/sends/offline').json()['status']=='queued'
            assert fake.calls==[]
        fake.connected=fake.api_ready=True
        assert terminal(c,'offline')['status']=='sent'
        assert [route for _,route in fake.calls]==[('group','g','x')]


def test_real_sdk_native_url_upload_and_inbound_identity(tmp_path,monkeypatch):
    import bridge.sdk as sdk
    cfg=Settings(data=tmp_path,token=TOKEN,authorized={'group:g'})
    store=Store(cfg); backend=sdk.OfficialBackend(store)
    async def validate(url,hosts): return url
    monkeypatch.setattr(sdk,'validate_public_media_url',validate)
    calls=[]
    async def upload(api,http,scene,chat,url,file_type,file_name=None):
        assert scene=='group' and chat=='g' and url=='https://cdn.qq.com/a?sig=secret'
        calls.append('upload')
        return 'native-token'
    monkeypatch.setattr(sdk,'upload_by_url',upload)
    class API:
        async def post_group_message(self,chat,msg):
            assert msg.media.file_info=='native-token'
            calls.append('send')
            return {'id':'out'}
    backend.api=API()
    body=dict(media_url='https://cdn.qq.com/a?sig=secret',media_kind='image',text='x',markdown=False,scene='group',chat_id='g')
    assert asyncio.run(backend.send(body,('group','g',None)))['id']=='out'
    assert calls==['upload','send']
    raw=dict(id='incoming',timestamp=iso(),group_openid='g',author=dict(member_openid='opaque',username='Name',member_role='admin',bot=False,avatar='https://cdn.qq.com/avatar',union_openid='not-qq'),content='hi',mentions=[dict(id='other',username='Other',secret='ignore')],attachments=[dict(url='https://cdn.qq.com/image',width=640,height=480,asr_refer_text='platform')])
    asyncio.run(backend.on_message('GROUP_AT_MESSAGE_CREATE',raw))
    msg=store.messages(0,10)['items'][0]
    assert msg['sender']['username']=='Name' and msg['sender']['member_role']=='admin'
    assert msg['sender_profile']['qq_number'] is None
    assert msg['mentions'][0]['user_id']=='other' and msg['mentions'][0]['source']=='raw_event'
    assert 'secret' not in str(msg['mentions'])
    assert msg['attachments'][0]['width']==640 and msg['attachments'][0]['height']==480
    assert msg['asr_text']=='platform'
    assert RETIRED_REPLY_FIELDS.isdisjoint(msg)
    assert msg['proactive_allowed']
    store.db.close()


@pytest.mark.parametrize('kind,expected_type,extension', [('image',1,'png'),('video',2,'mp4'),('voice',3,'wav'),('file',4,'pdf')])
def test_url_all_media_kinds_and_reserved_sequence(tmp_path,monkeypatch,kind,expected_type,extension):
    import bridge.sdk as sdk
    store=Store(Settings(data=tmp_path,token=TOKEN))
    backend=sdk.OfficialBackend(store)
    async def validate(url,hosts): return url
    monkeypatch.setattr(sdk,'validate_public_media_url',validate)
    seen=[]
    async def upload(api,http,scene,chat,url,file_type,file_name=None):
        assert chat=='u' and file_type==expected_type
        assert url==f'https://cdn.qq.com/example.{extension}'
        seen.append('upload')
        return 'url-media-token'
    monkeypatch.setattr(sdk,'upload_by_url',upload)
    class API:
        async def post_c2c_message(self,chat,msg):
            assert msg.msg_seq==3 and msg.msg_type==7 and msg.msg_id=='original-id'
            assert msg.media.file_info=='url-media-token'
            seen.append('send')
            return {'id':'out'}
    backend.api=API()
    seq=store.observe(dict(message_id='original-id',scene='c2c',chat_id='u',user_id='u',timestamp=iso()))
    body=dict(media_url=f'https://cdn.qq.com/example.{extension}',media_kind=kind,text='caption',markdown=False,
              reply_to=seq,_msg_seq=3)
    assert asyncio.run(backend.send(body,('c2c','u','original-id')))['id']=='out'
    assert seen==['upload','send']
    store.db.close()


def test_profile_keeps_name_when_next_event_lacks_it(tmp_path):
    store=Store(Settings(data=tmp_path,token=TOKEN))
    seq=store.observe(dict(message_id='a',scene='group',chat_id='g',user_id='u',timestamp=iso(),sender={'username':'Alice'}))
    store.observe(dict(message_id='b',scene='group',chat_id='g',user_id='u',timestamp=iso(),sender={'member_role':'admin'}))
    assert store.profile('group','g','u')['username']=='Alice'
    assert store.message(seq)['sender']['username']=='Alice'
    assert store.profile('group','g','u')['member_role']=='admin'
    store.db.close()


def test_legacy_history_interleaves_and_restarts(tmp_path):
    cfg=Settings(data=tmp_path,token=TOKEN)
    store=Store(cfg)
    start=time.time()-100
    one=dict(message_id='first',scene='c2c',chat_id='u',user_id='u',timestamp=iso(start),received_at=iso(start))
    two=dict(message_id='second',scene='c2c',chat_id='u',user_id='u',timestamp=iso(start+20),received_at=iso(start+20))
    with store.db:
        store.db.execute('INSERT INTO messages(message_id,scene,chat_id,payload) VALUES(?,?,?,?)',('first','c2c','u',json.dumps(one)))
        store.db.execute('INSERT INTO messages(message_id,scene,chat_id,payload) VALUES(?,?,?,?)',('second','c2c','u',json.dumps(two)))
        payload=dict(idempotency_key='old',reply_to=1,text='middle')
        store.db.execute('INSERT INTO sends VALUES(?,?,?,?,?,?,?,?)',('old','fp',json.dumps(payload),'sent',iso(start+10),iso(start+10),None,'{}'))
    store.db.close()
    for _ in range(2):
        store=Store(cfg)
        history=store.session_history('c2c','u',0,50,'all')['items']
        assert [x['direction'] for x in history]==['in','out','in']
        assert history[1]['timestamp']==iso(start+10)
        store.db.close()


def _url_backend(tmp_path, monkeypatch, upload_impl):
    import bridge.sdk as sdk
    cfg=Settings(data=tmp_path,token=TOKEN,authorized={'c2c:u'})
    store=Store(cfg); backend=sdk.OfficialBackend(store)
    backend.run=Fake().run; backend.connected=backend.api_ready=True
    async def validate(url,hosts): return url
    monkeypatch.setattr(sdk,'validate_public_media_url',validate)
    monkeypatch.setattr(sdk,'upload_by_url',upload_impl)
    class API:
        async def post_c2c_message(self,chat,msg):
            return {'id':'out'}
    backend.api=API()
    return store, backend


def test_upload_bizcode_reason_is_reported(tmp_path, monkeypatch):
    """A format rejection must surface the platform code and its meaning."""
    from bridge.uploader import UploadError
    async def upload(*a, **k):
        raise UploadError(400, 850019)
    store, backend = _url_backend(tmp_path, monkeypatch, upload)
    app=create_app(store.cfg,backend)
    with TestClient(app,headers=AUTH) as c:
        c.post('/v1/messages/send',json=dict(idempotency_key='fmt',scene='c2c',chat_id='u',
            media_url='https://cdn.qq.com/a.bin',media_kind='file'))
        result=terminal(c,'fmt')
        assert result['status']=='failed' and result['stage']=='upload'
        assert result['error_details']=={'status_code':400,'bizcode':850019}
        assert 'unsupported media format' in result['error']
        # Not a download problem, so no local retry is attempted.
        assert result['error'].count('bridge could not fetch') == 0
    store.db.close()


def test_upload_falls_back_to_local_copy(tmp_path, monkeypatch):
    """850026 means the platform could not fetch the URL; retry with our own copy."""
    import bridge.sdk as sdk
    from bridge.uploader import UploadError
    seen=[]
    async def upload(*a, **k):
        seen.append('url')
        raise UploadError(400, 850026)
    store, backend = _url_backend(tmp_path, monkeypatch, upload)
    @asynccontextmanager
    async def download(url,media_dir,remaining_bytes,*,allowed_hosts=None):
        assert url=='https://cdn.qq.com/a.png'
        assert media_dir==store.media_dir and remaining_bytes==store.cfg.max_media
        path=media_dir/'.url-fallback-test.tmp'
        path.write_bytes(b'media-bytes')
        seen.append('download')
        try:
            yield path
        finally:
            path.unlink()
    async def local(api,http,scene,chat,path,file_type,file_name):
        assert (scene,chat,file_type)==('c2c','u',1)
        assert isinstance(path,Path) and path.read_bytes()==b'media-bytes'
        seen.append('local')
        return 'local-token'
    monkeypatch.setattr(sdk,'download_media',download)
    monkeypatch.setattr(sdk,'upload_local_copy',local)
    app=create_app(store.cfg,backend)
    with TestClient(app,headers=AUTH) as c:
        c.post('/v1/messages/send',json=dict(idempotency_key='fallback',scene='c2c',chat_id='u',
            media_url='https://cdn.qq.com/a.png',media_kind='image'))
        assert terminal(c,'fallback')['status']=='sent'
        assert seen==['url','download','local']
        assert list(store.media_dir.iterdir())==[]
    store.db.close()


def test_upload_reports_both_failures(tmp_path, monkeypatch):
    import bridge.sdk as sdk
    from bridge.uploader import UploadError
    async def upload(*a, **k):
        raise UploadError(400, 850026)
    store, backend = _url_backend(tmp_path, monkeypatch, upload)
    attempted=[]
    @asynccontextmanager
    async def download(url,media_dir,remaining_bytes,*,allowed_hosts=None):
        attempted.append(url)
        if url=='https://cdn.qq.com/a.png':
            raise ValueError('unreachable')
        yield None
    monkeypatch.setattr(sdk,'download_media',download)
    app=create_app(store.cfg,backend)
    with TestClient(app,headers=AUTH) as c:
        c.post('/v1/messages/send',json=dict(idempotency_key='both',scene='c2c',chat_id='u',
            media_url='https://cdn.qq.com/a.png',media_kind='image'))
        result=terminal(c,'both')
        assert result['status']=='failed' and result['stage']=='upload'
        assert 'could not download' in result['error'] and 'bridge could not fetch' in result['error']
        assert result['error_details']['bizcode']==850026
    store.db.close()


def test_uploader_parses_platform_code(monkeypatch):
    import asyncio as aio
    from bridge import uploader
    class Resp:
        status_code=400
        def json(self): return {'code':850026,'message':'download failed'}
    class Http:
        async def post(self,*a,**k): return Resp()
    class Api:
        async def ensure_token(self): return 'token'
    async def scenario():
        try:
            await uploader.upload_by_url(Api(),Http(),'c2c','u','https://cdn.qq.com/a.png',1,'a.png')
        except uploader.UploadError as exc:
            return exc
        raise AssertionError('expected UploadError')
    exc=aio.run(scenario())
    assert exc.status_code==400 and exc.bizcode==850026 and exc.can_retry_locally


def test_undocumented_upload_code_still_retries_locally():
    from bridge.uploader import UploadError
    exc=UploadError(400, 40093007)
    assert exc.can_retry_locally
    assert '40093007' in exc.reason
    for code in (850019, 850031, 850018):
        assert not UploadError(400, code).can_retry_locally


def test_group_info_cached_once(tmp_path):
    import bridge.sdk as sdk
    cfg=Settings(data=tmp_path,token=TOKEN)
    store=Store(cfg); backend=sdk.OfficialBackend(store)
    calls=[]
    class API:
        async def request(self,route):
            calls.append('info')
            return {'group_openid':'g','group_name':'读书分享会','group_finger_memo':'每周共读',
                    'group_class_text':'文化','group_tags':['阅读'],'group_member_num':256,
                    'group_avatar_url':'//cdn.qq.com/group.png','secret':'ignore'}
    backend.api=API()
    async def scenario():
        await backend._load_group_info('g')
        await backend._load_group_info('g')
    asyncio.run(scenario())
    assert calls==['info']
    info=store.group_info('g')
    assert info['group_name']=='读书分享会' and info['group_member_num']==256
    assert info['avatar']=='https://cdn.qq.com/group.png'
    assert 'secret' not in info and 'group_openid' not in info
    store.db.close()


def test_group_info_unavailable_is_cached(tmp_path):
    import bridge.sdk as sdk
    cfg=Settings(data=tmp_path,token=TOKEN)
    store=Store(cfg); backend=sdk.OfficialBackend(store)
    calls=[]
    class API:
        async def request(self,route):
            calls.append('info'); raise RuntimeError('QQ Bot API error [403] /v2/groups/x/info: no permission')
    backend.api=API()
    async def scenario():
        await backend._load_group_info('g')
        await backend._load_group_info('g')
    asyncio.run(scenario())
    assert calls==['info'] and store.group_info('g')=={'unavailable':True}
    store.db.close()


def test_sessions_include_group_info(tmp_path):
    cfg=Settings(data=tmp_path,token=TOKEN)
    app=create_app(cfg,Fake())
    with TestClient(app,headers=AUTH) as c:
        store=app.state.store
        store.observe(dict(message_id='g1',scene='group',chat_id='g',user_id='u',timestamp=iso()))
        store.set_group_info('g',{'group_name':'读书分享会','group_member_num':12})
        item=c.get('/v1/sessions').json()['items'][0]
        assert item['group']['group_name']=='读书分享会'
        store.observe(dict(message_id='c1',scene='c2c',chat_id='u',user_id='u',timestamp=iso()))
        c2c=next(x for x in c.get('/v1/sessions').json()['items'] if x['scene']=='c2c')
        assert 'group' not in c2c


@pytest.mark.parametrize('raw,mentions,expected',[
    ('<faceType=1,faceId="344",ext="eyJ0ZXh0Ijoi5aSn6IKl6bG8In0=">',None,'[表情:大肥鱼]'),
    ('<faceType=1,faceId="344">',None,'[表情]'),
    ('<@all>',None,'[@全体成员]'),
    ('<@9A3022E375040EB36BE142F0B4402246>',
     [{'user_id':'9A3022E375040EB36BE142F0B4402246','username':'蝉'}],'[@蝉]'),
    ('<@9A3022E375040EB36BE142F0B4402246>',None,'[@成员]'),
    ('欢迎欢迎',None,'欢迎欢迎'),
    ('<@all> 开会 <faceType=1,faceId="9">',None,'[@全体成员] 开会 [表情]'),
])
def test_markup_normalisation(raw,mentions,expected):
    from bridge.views import normalize_text
    assert normalize_text(raw,mentions)==expected


def test_lean_message_normalises_but_full_keeps_raw(tmp_path):
    cfg=Settings(data=tmp_path,token=TOKEN)
    app=create_app(cfg,Fake())
    with TestClient(app,headers=AUTH) as c:
        store=app.state.store
        store.observe(dict(message_id='m',scene='group',chat_id='g',user_id='u',timestamp=iso(),
            content='<@9A3022E375040EB36BE142F0B4402246> 你看这个 <faceType=1,faceId="344",ext="eyJ0ZXh0Ijoi5aSn6IKl6bG8In0=">',
            mentions=[{'user_id':'9A3022E375040EB36BE142F0B4402246','username':'蝉'}]))
        lite=c.get('/v1/messages?detail=lite').json()['items'][0]
        assert lite['text']=='[@蝉] 你看这个 [表情:大肥鱼]'
        full=c.get('/v1/messages?detail=full').json()['items'][0]
        assert full['content'].startswith('<@9A3022')
