from test_f10_admin_http import setup, login, P
from admin.ui import router


def test_degraded_source_edit(setup):
    c, app, admin = setup
    app.include_router(router)
    h = login(c)
    p = app.state.pipeline
    p.profile_errors = {'portfolio': 'ProviderUnavailable'}
    p.admin_gate.blocked.add('portfolio')
    row = next(x for x in c.get(P+'/collections').json() if x['mode']=='portfolio')
    assert row['blocked'] and not row['source_blocked']
    assert c.get(P+'/documents',params={'mode':'portfolio'}).json()=={'a.md':'unverified'}
    b = {'mode':'portfolio','name':'fix01.md','content':'synthetic'}
    r = c.put(P+'/source',json=b,headers=h)
    assert r.status_code==200,r.text
    rev = r.json()['revision']
    assert c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h).status_code==503
    p.admin_gate.writers.add('portfolio')
    assert c.put(P+'/source',json={**b,'revision':rev},headers=h).status_code==409
    p.admin_gate.writers.clear()
    p.profile_errors['portfolio']='RuntimeError'
    assert c.put(P+'/source',json={**b,'revision':rev},headers=h).status_code==503
    p.profile_errors['portfolio']='ProviderUnavailable'
    with admin.state.db() as db:
        db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",('x','portfolio','failed','recovery_required',0,None,None))
    assert c.put(P+'/source',json={**b,'revision':rev},headers=h).status_code==409
    with admin.state.db() as db: db.execute('DELETE FROM jobs')
    assert c.post(P+'/source/delete',json={'mode':'portfolio','name':'fix01.md','revision':rev},headers=h).status_code==200
