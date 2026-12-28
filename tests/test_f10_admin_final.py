from test_f10_admin_http import setup, login, P
from admin.ui import router
from admin.profile_settings import apply_saved
from admin import router as routes
import time

def test_profile_save(setup):
    c,app,admin=setup; app.include_router(router); h=login(c)
    url=P+'/ui/profile'; d=c.get(url,params={'mode':'portfolio'}).json()
    b={'mode':'portfolio','revision':d['revision'],'top_k':5,'max_tokens':100,'temperature':0.5}
    assert c.put(url,json=b).status_code==403
    assert c.put(url,json={**b,'top_k':0},headers=h).status_code==422
    assert c.put(url,json={**b,'mode':'package'},headers=h).status_code==403
    assert c.put(url,json=b,headers=h).status_code==200
    assert c.put(url,json=b,headers=h).status_code==409
    assert c.get(url,params={'mode':'portfolio'}).json()['saved']['top_k']==5
    apply_saved(admin.state,app.state.pipeline.knowledge_bases,{'portfolio'})
    assert app.state.pipeline.knowledge_bases['portfolio']['top_k']==5

def test_restore(setup,monkeypatch):
    c,app,admin=setup; app.include_router(router); h=login(c)
    monkeypatch.setattr(routes,'synchronize',lambda *a,**kw:1)
    def wait(j):
        for _ in range(100):
            row=c.get(P+'/jobs/'+j).json()
            if row['status'] in ('succeeded','failed') and not app.state.pipeline.admin_gate.writers: return row
            time.sleep(.02)
        raise AssertionError('timeout')
    j=c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h).json()['id']; assert wait(j)['status']=='succeeded'
    src=app.state.pipeline.knowledge_bases['portfolio']['data_dir']; (src/'a.md').write_text('changed'); (src/'b.md').write_text('new')
    b={'mode':'portfolio','snapshot':j}; url=P+'/ui/restore'
    assert c.post(url,json=b).status_code==403
    assert c.post(url,json={**b,'mode':'package'},headers=h).status_code==403
    assert c.post(url,json={**b,'snapshot':'../x'},headers=h).status_code==422
    res=c.post(url,json=b,headers=h); assert res.status_code==202,res.text
    assert wait(res.json()['id'])['status']=='succeeded'
    assert (src/'a.md').read_text()=='test' and not (src/'b.md').exists()

def test_restore_replay(tmp_path):
    from admin.restore import replay
    a=tmp_path/'a'; b=tmp_path/'b'; a.mkdir(); b.mkdir(); (a/'a.md').write_text('old'); (b/'b.md').write_text('new'); (b/'keep').mkdir()
    replay(a,b); replay(a,b)
    assert (b/'a.md').read_text()=='old' and not (b/'b.md').exists() and (b/'keep').is_dir()
