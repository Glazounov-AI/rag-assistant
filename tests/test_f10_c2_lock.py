import os
import subprocess
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1] / 'assistant_api'
sys.path.insert(0, str(ROOT))
from admin.process_lock import ProcessLock

def test_cli_excluded_and_released(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT), RAG_DB_DIR=str(tmp_path), RAG_ADMIN_ENABLED='0')
    cmd = [sys.executable, '-c', 'from admin.process_lock import cli_owner; cli_owner()']
    lock = ProcessLock(tmp_path / 'admin' / 'owner.lock')
    lock.acquire()
    try:
        assert subprocess.run(cmd, env=env, capture_output=True, timeout=15).returncode != 0
    finally:
        lock.close()
    assert subprocess.run(cmd, env=env, capture_output=True, timeout=15).returncode == 0
    env['RAG_ADMIN_ENABLED'] = '1'
    assert subprocess.run(cmd, env=env, capture_output=True, timeout=15).returncode != 0

def test_abrupt_owner_exit(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    path = tmp_path / 'owner.lock'
    cmd = [sys.executable, '-c', 'from admin.process_lock import ProcessLock; import sys,os; l=ProcessLock(sys.argv[1]); l.acquire(); os._exit(9)', str(path)]
    assert subprocess.run(cmd, env=env, timeout=15).returncode == 9
    lock = ProcessLock(path); lock.acquire(); lock.close()
