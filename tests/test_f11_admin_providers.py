from test_f10_admin_http import setup, login, P
from admin.ui import router
from admin.profile_settings import apply_saved
from types import SimpleNamespace

def test_provider_profile(setup):
    c,app,admin=setup; app.include_router(router); h=login(c)
    url=P+'/ui/profile'; d=c.get(url,params={'mode':'portfolio'}).json()
    b={'mode':'portfolio','revision':d['revision'],'top_k':5,'max_tokens':100,'temperature':0.5,'generation_provider':'gigachat','model':'GigaChat'}
    assert c.put(url,json={**b,'embedding_provider':'gigachat'},headers=h).status_code==422
    assert c.put(url,json=b,headers=h).status_code==200
    assert c.put(url,json=b,headers=h).status_code==409
    apply_saved(admin.state,app.state.pipeline.knowledge_bases,{'portfolio'})
    assert app.state.pipeline.knowledge_bases['portfolio']['generation_provider']=='gigachat'
    assert app.state.pipeline.knowledge_bases['portfolio']['model']=='GigaChat'

def test_probe(setup,monkeypatch):
    from providers.registry import registry
    c,app,admin=setup; app.include_router(router)
    url=P+'/ui/provider-test'; b={'mode':'portfolio','provider':'gigachat','model':'GigaChat','capability':'generation'}
    assert c.post(url,json=b).status_code==401
    h=login(c)
    assert c.post(url,json=b).status_code==403
    monkeypatch.setattr(registry,'generation',lambda *a,**k:SimpleNamespace(complete=lambda **kw:SimpleNamespace(content='OK')))
    assert c.post(url,json=b,headers=h).json()=={'ok':True}
    assert c.post(url,json={**b,'mode':'package'},headers=h).status_code==403
    def fail(*a,**k): raise RuntimeError('secret')
    monkeypatch.setattr(registry,'generation',fail)
    res=c.post(url,json=b,headers=h)
    assert res.status_code==502 and 'secret' not in res.text
