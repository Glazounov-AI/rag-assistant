from test_f10_admin_http import setup, login, P
from admin.ui import router

def test_ui_and_edit(setup):
    c,app,admin=setup
    app.include_router(router)
    assert c.get('/admin/').status_code==200
    assert c.get('/admin/assets/app.js').status_code==200
    assert c.get(P+'/source',params={'mode':'portfolio','name':'a.md'}).status_code==401
    h=login(c)
    b={'mode':'portfolio','name':'b.md','content':'hello'}
    assert c.put(P+'/source',json=b).status_code==403
    r=c.put(P+'/source',json=b,headers=h); assert r.status_code==200,r.text
    rev=r.json()['revision']
    assert c.put(P+'/source',json=b,headers=h).status_code==409
    assert c.put(P+'/source',json={**b,'name':'../bad.md'},headers=h).status_code==422
    assert c.put(P+'/source',json={**b,'mode':'package'},headers=h).status_code==403
    assert c.post(P+'/source/delete',json={'mode':'portfolio','name':'b.md','revision':rev},headers=h).status_code==200
    assert c.get(P+'/ui/profiles').status_code==200
    assert c.get(P+'/ui/snapshots').status_code==200
    app.state.admin=None
    assert c.get('/admin/').status_code==404
