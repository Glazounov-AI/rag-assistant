"""Host-side isolated Docker acceptance; no production mounts."""
import os, sys, json, time, subprocess, uuid, urllib.request, urllib.error, http.cookiejar
from pathlib import Path
root=Path(__file__).resolve().parent
image='f10-final-rag-assistant:test'; name='f10-final-'+uuid.uuid4().hex; volume=name+'-data'; port=9996
base=f'http://127.0.0.1:{port}'; csrf=''; opener=None

def docker(*args):
    return subprocess.check_output(['docker',*args],text=True,timeout=120).strip()
def req(path, data=None, method=None, status=200, token=True):
    headers={'Content-Type':'application/json'}
    if token: headers['X-CSRF-Token']=csrf
    r=urllib.request.Request(base+path, None if data is None else json.dumps(data).encode(),headers,method=method)
    try: response=opener.open(r,timeout=10)
    except urllib.error.HTTPError as e: response=e
    with response:
        assert response.code==status,(path,response.code,status)
        raw=response.read(); return json.loads(raw) if raw and 'json' in response.headers.get('Content-Type','') else raw

def start():
    global opener,csrf
    print('[START] Starting isolated container', flush=True)
    docker('run','-d','--name',name,'--cap-drop','ALL','--security-opt','no-new-privileges','-p',f'127.0.0.1:{port}:9996','--mount',f'type=volume,source={volume},target=/data,volume-nocopy','--mount',f'type=bind,source={root},target=/accept,readonly','-e','PYTHONPATH=/app/assistant_api','-e','F10_BIND=0.0.0.0','--entrypoint','python',image,'/accept/persistent_server.py')
    opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    for attempt in range(60):
        state = docker('inspect','--format','{{.State.Status}}',name)
        if state != 'running':
            subprocess.run(['docker','logs',name],timeout=30,check=False)
            raise RuntimeError(f'Container stopped: {state}')
        try:
            req('/health/ready')
            print('[PASS] Container ready', flush=True)
            break
        except (OSError,AssertionError):
            if attempt % 10 == 0:
                print(f'[WAIT] Readiness attempt {attempt+1}/60', flush=True)
            time.sleep(1)
    else:
        raise RuntimeError('Readiness timeout')
    req('/admin/api/collections',status=401)
    csrf=req('/admin/api/auth/login',{'password':'f10-local-only'})['csrf']
def source(): return req('/admin/api/source?mode=support&name=crash.md')
def jobs(): return req('/admin/api/jobs')
def waitjob(job):
    for _ in range(120):
        j=req('/admin/api/jobs/'+job)
        if j['status']=='succeeded':return
        assert j['status'] in ('queued','running'),j
        time.sleep(.5)
    raise RuntimeError('Job timeout')
try:
    print('[1/7] Creating isolated volume', flush=True)
    docker('volume','create',volume)
    docker('run','--rm','--network','none',
           '--user','0:0',
           '--mount',f'type=volume,source={volume},target=/data,volume-nocopy',
           '--entrypoint','sh',image,'-c',
           'chown 0:0 /data && chmod 700 /data && touch /data/.initialized && ls -ldn /data')
    print('[PASS] Volume initialized', flush=True)
    start()
    print('[2/7] Authorization and CSRF checks', flush=True)
    req('/admin/api/sync/jobs',{'mode':'support'},status=403,token=False)
    req('/admin/api/source?mode=support&name=../x.md',status=422)
    req('/admin/api/source',{'mode':'support','name':'crash.md','content':'Initial document','revision':None},method='PUT')
    print('[3/7] Initial indexing', flush=True)
    waitjob(req('/admin/api/sync/jobs',{'mode':'support'},status=202)['id'])
    req('/admin/api/source',{'mode':'support','name':'crash.md','content':'F10 BLOCK MARKER changed document','revision':source()['revision']},method='PUT')
    print('[4/7] Crash barrier', flush=True)
    docker('exec',name,'touch','/data/hold')
    job=req('/admin/api/sync/jobs',{'mode':'support'},status=202)['id']
    for _ in range(120):
        if docker('exec',name,'sh','-c','test -f /data/entered && echo yes || true')=='yes':break
        time.sleep(.5)
    else: raise RuntimeError('Crash barrier not reached')
    req('/admin/api/documents?mode=support',status=503)
    print('[5/7] Forced shutdown', flush=True)
    docker('kill',name);docker('rm',name)
    docker('run','--rm','--network','none','--mount',f'type=volume,source={volume},target=/data,volume-nocopy','--entrypoint','sh',image,'-c','rm -f /data/hold /data/entered')
    print('[6/7] Restart and recovery', flush=True)
    start()
    assert source()['content']=='F10 BLOCK MARKER changed document'
    assert req('/admin/api/documents?mode=support')['crash.md']=='current'
    assert req('/admin/api/jobs/'+job)['phase']=='startup_reconciled'
    req('/admin/api/auth/logout',{});req('/admin/api/collections',status=401)
    print('[7/7] Offline backup and restore', flush=True)
    docker('stop',name);docker('rm',name)
    docker('run','--rm','--network','none','--mount',f'type=volume,source={volume},target=/data,volume-nocopy','-e','PYTHONPATH=/app/assistant_api','--entrypoint','python',image,'-c',"from admin.backup import transfer,inventory; from pathlib import Path; import tempfile; t=tempfile.TemporaryDirectory(); p=Path(t.name); transfer('/data',p/'backup'); transfer(p/'backup',p/'restored',True); assert inventory(Path('/data'))==inventory(p/'restored'); print('OFFLINE BACKUP RESTORE PASS')")
    print('F10-FINAL PERSISTENCE CRASH SECURITY BACKUP PASS')
finally:
    subprocess.run(['docker','logs',name],check=False)
    subprocess.run(['docker','rm','-f',name],check=False)
    subprocess.run(['docker','volume','rm',volume],check=False)
