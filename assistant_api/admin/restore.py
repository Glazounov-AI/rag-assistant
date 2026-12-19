"""Replay top-level knowledge documents from an immutable job snapshot."""
import os, tempfile, shutil
from pathlib import Path
EXT = {'.md','.txt','.markdown'}
def files(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir(): raise ValueError('Invalid source directory')
    result={}
    for x in root.iterdir():
        if x.suffix.lower() in EXT:
            if x.is_symlink() or not x.is_file(): raise ValueError('Invalid source file')
            result[x.name]=x
    return result

def replay(snapshot, target):
    source=files(snapshot); current=files(target)
    if not source: raise ValueError('Empty snapshot')
    for name, path in source.items():
        fd,tmp=tempfile.mkstemp(dir=target,prefix='.restore-')
        try:
            with os.fdopen(fd,'wb') as out, path.open('rb') as inp:
                shutil.copyfileobj(inp,out); out.flush(); os.fsync(out.fileno())
            os.replace(tmp,Path(target)/name)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    for name in current.keys()-source.keys(): current[name].unlink()
