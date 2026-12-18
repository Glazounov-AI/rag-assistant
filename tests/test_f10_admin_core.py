import sys
from pathlib import Path
import threading
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'assistant_api'))
from admin.state import State,password_hash
from admin.storage import seed
from admin.coordinator import Coordinator,Busy


def test_seed_preserves_edits(tmp_path):
    src=tmp_path/'src'; src.mkdir(); (src/'a.md').write_text('old')
    dst=seed(src,tmp_path/'dst'); (dst/'a.md').unlink()
    seed(src,dst)
    assert not (dst/'a.md').exists()


def test_auth(tmp_path):
    s=State(tmp_path/'admin.db'); expected=password_hash('secret')
    pair,code=s.login('secret',expected)
    assert code==200 and s.session(pair[0]) and not s.session('invalid')
    for _ in range(5): assert s.login('wrong',expected)[1]==401
    assert s.login('secret',expected)[1]==429


def test_gate_failure_and_recovery():
    gate=Coordinator()
    with pytest.raises(ValueError):
        with gate.write('portfolio'):
            with pytest.raises(Busy):
                with gate.read('portfolio'): pass
            with gate.read('support'): pass
            raise ValueError()
    with pytest.raises(Busy):
        with gate.read('portfolio'): pass
    with gate.write('portfolio'): pass
    with gate.read('portfolio'): pass


def test_writer_drains_readers():
    gate=Coordinator(); entered=threading.Event(); done=threading.Event()
    def writer():
        entered.set()
        with gate.write('support'): done.set()
    with gate.read('support'):
        t=threading.Thread(target=writer); t.start(); assert entered.wait(1)
        assert not done.wait(.05)
    t.join(2); assert done.is_set()


def test_persistent_profiles_preserve_changes(tmp_path):
    from admin.storage import persistent_profiles
    src = tmp_path / 'src'; src.mkdir()
    (src / 'profile.json').write_text('{}')
    root = tmp_path / 'root'
    target = Path(persistent_profiles(src, root, 'retrieval'))
    (target / 'profile.json').write_text('{"edited": true}')
    assert Path(persistent_profiles(src, root, 'retrieval')).joinpath('profile.json').read_text() == '{"edited": true}'
    assert (src / 'profile.json').read_text() == '{}'
    assert persistent_profiles('', root, 'generation') == ''


def test_profile_escape_rejected(tmp_path):
    from admin.storage import persistent_profiles
    src = tmp_path / 'src'; src.mkdir()
    (src / 'profile.json').write_text('{"prompt_file":"../secret"}')
    with pytest.raises(ValueError):
        persistent_profiles(src, tmp_path / 'root', 'retrieval')


def test_process_lock_excludes_other_process_and_releases(tmp_path):
    import subprocess
    from admin.process_lock import ProcessLock
    path = tmp_path / 'owner.lock'
    module_root = Path(__file__).resolve().parents[1] / 'assistant_api'
    code = 'import sys; sys.path.insert(0,sys.argv[1]); from admin.process_lock import ProcessLock; lock=ProcessLock(sys.argv[2]); lock.acquire(); lock.close()'
    args = [sys.executable, '-c', code, str(module_root), str(path)]
    lock = ProcessLock(path)
    lock.acquire()
    try:
        assert subprocess.run(args, capture_output=True).returncode != 0
    finally:
        lock.close()
    assert subprocess.run(args, capture_output=True).returncode == 0


def test_process_lock_released_after_abrupt_exit(tmp_path):
    import subprocess
    from admin.process_lock import ProcessLock
    path = tmp_path / 'owner.lock'
    module_root = Path(__file__).resolve().parents[1] / 'assistant_api'
    code = 'import sys,os; sys.path.insert(0,sys.argv[1]); from admin.process_lock import ProcessLock; lock=ProcessLock(sys.argv[2]); lock.acquire(); os._exit(17)'
    assert subprocess.run([sys.executable,'-c',code,str(module_root),str(path)]).returncode == 17
    lock = ProcessLock(path)
    lock.acquire()
    lock.close()


def test_pending_snapshot_recovery(tmp_path):
    from admin.recovery import pending_snapshots
    state = State(tmp_path / 'admin.db')
    job = 'a' * 32
    with state.db() as db:
        db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)', (job,'portfolio','running','index',1,None,None))
    with pytest.raises(RuntimeError, match='missing'):
        pending_snapshots(state,tmp_path,{'portfolio'})
    snapshot = tmp_path / 'snapshots' / job
    snapshot.mkdir(parents=True)
    assert pending_snapshots(state,tmp_path,{'portfolio'}) == {'portfolio': (job,snapshot)}
    state.update(job,'interrupted','startup_reconciled')
    assert pending_snapshots(state,tmp_path,{'portfolio'}) == {}


def test_snapshot_failure_not_replayed(tmp_path):
    from admin.recovery import pending_snapshots
    state = State(tmp_path / 'admin.db')
    with state.db() as db:
        db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)', ('b'*32,'portfolio','failed','snapshot_failed',1,None,None))
    assert pending_snapshots(state,tmp_path,{'portfolio'}) == {}


def test_offline_backup_restore(tmp_path):
    import sqlite3
    from admin.backup import transfer
    root=tmp_path/'data'; (root/'db').mkdir(parents=True); (root/'rag').mkdir()
    with sqlite3.connect(root/'db/test.db') as db:
        db.execute('create table t(x)'); db.execute('insert into t values (42)')
    (root/'rag/a.md').write_text('original')
    backup=tmp_path/'backup'; restored=tmp_path/'restored'
    transfer(root,backup)
    (root/'rag/a.md').write_text('changed')
    transfer(backup,restored,True)
    assert (restored/'rag/a.md').read_text()=='original'
    with sqlite3.connect(restored/'db/test.db') as db:
        assert db.execute('select x from t').fetchone()==(42,)
    with pytest.raises(ValueError): transfer(backup,root,True)


def test_backup_rejects_tampering_and_overlap(tmp_path):
    from admin.backup import transfer
    root=tmp_path/'data'; (root/'db').mkdir(parents=True); (root/'rag').mkdir()
    (root/'rag/a').write_text('original')
    with pytest.raises(ValueError): transfer(root,root/'backup')
    backup=tmp_path/'backup'; transfer(root,backup)
    (backup/'payload/rag/a').write_text('tampered')
    with pytest.raises(ValueError): transfer(backup,tmp_path/'restored',True)
    assert not (tmp_path/'restored').exists()


def test_backup_rejects_active_owner(tmp_path):
    from admin.backup import transfer
    from admin.process_lock import ProcessLock
    root=tmp_path/'data'; (root/'db').mkdir(parents=True); (root/'rag').mkdir()
    lock=ProcessLock(root/'db/admin/owner.lock'); lock.acquire()
    try:
        with pytest.raises(OSError): transfer(root,tmp_path/'backup')
    finally: lock.close()
