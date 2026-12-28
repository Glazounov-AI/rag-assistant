"""Bounded import/ZIP/mirror planner. No mutations or paid calls at preview."""
import base64
import binascii
import hashlib
import io
import json
import re
import stat
import unicodedata
import zipfile
from pathlib import Path

from admin.sync import preview
from object_registry import read_object

MAX_DOC=1_000_000
MAX_FILES=100
MAX_TOTAL=16_000_000
MAX_WIRE=24_000_000
MAX_SOURCE_FILES=5000
MAX_SOURCE_BYTES=256_000_000
EXT={".txt",".md",".markdown"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")


def unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key]=value
    return result


def decode(value,limit):
    if not isinstance(value,str) or len(value)>4*((limit+2)//3):
        raise ValueError("Encoded file too large or invalid")
    try:
        data=base64.b64decode(value,validate=True)
    except (ValueError,binascii.Error):
        raise ValueError("Invalid base64") from None
    if len(data)>limit:
        raise ValueError("File too large")
    return data


def filename(name):
    if not isinstance(name,str) or unicodedata.normalize("NFC",name)!=name or not re.fullmatch(r"[\w][\w .-]{0,180}\.(?:md|txt|markdown)",name,re.I) or ".." in name:
        raise ValueError("Invalid document filename")
    if name.split(".")[0].strip().casefold() in {"con","prn","aux","nul",*("com"+str(i) for i in range(1,10)),*("lpt"+str(i) for i in range(1,10))}:
        raise ValueError("Reserved document filename")
    return name


def document(data):
    if not data or len(data)>MAX_DOC:
        raise ValueError("Empty or oversized document")
    try:
        text=data.decode("utf-8")
    except UnicodeError:
        raise ValueError("Documents must be UTF-8") from None
    if not text.strip("\ufeff \t\r\n") or "\0" in text:
        raise ValueError("Empty or invalid document")
    return data


def safe_zip_path(path):
    if not isinstance(path,str) or len(path)>512 or chr(92) in path or ":" in path or chr(0) in path:
        raise ValueError("Unsafe ZIP path")
    bits=path.split("/")
    if len(bits)>4 or any(not x or x in (".","..") or x.endswith((".", " ")) or any(ord(c)<32 for c in x) for x in bits):
        raise ValueError("Unsafe ZIP path")
    return bits


def unpack(data,selection):
    """Reads bounded data from ZIP; never extracts to server paths."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members={}
            seen=set()
            infos=archive.infolist()
            if not infos or len(infos)>4*(MAX_FILES+1):
                raise ValueError("ZIP file count exceeds limit")
            if sum(x.file_size for x in infos)>MAX_TOTAL:
                raise ValueError("ZIP expanded size exceeds limit")
            for info in infos:
                is_dir=info.is_dir()
                path=info.filename[:-1] if is_dir else info.filename
                safe_zip_path(path)
                key=unicodedata.normalize("NFC",path).casefold()
                kind=stat.S_IFMT(info.external_attr>>16)
                if info.orig_filename!=info.filename or key in seen or kind not in (0,stat.S_IFDIR if is_dir else stat.S_IFREG) or info.flag_bits&1:
                    raise ValueError("Duplicate, encrypted or linked ZIP entry")
                if is_dir:
                    if info.file_size:
                        raise ValueError("Nonempty directory record")
                    seen.add(key)
                    continue
                if info.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED) or info.file_size>MAX_DOC or (info.file_size>65536 and info.file_size>max(1,info.compress_size)*200):
                    raise ValueError("ZIP size, ratio or compression not supported")
                seen.add(key)
                with archive.open(info) as stream:
                    payload=stream.read(MAX_DOC+1)
                if len(payload)!=info.file_size:
                    raise ValueError("ZIP member size mismatch")
                members[info.filename]=payload
                if len(members)>MAX_FILES+1:
                    raise ValueError("ZIP file count exceeds limit")
            filekeys={unicodedata.normalize("NFC",x).casefold() for x in members}
            if any("/".join(x.split("/")[:n]) in filekeys for x in seen for n in range(1,len(x.split("/")))):
                raise ValueError("ZIP file/directory path collision")
    except (zipfile.BadZipFile,RuntimeError,NotImplementedError,OverflowError,OSError) as exc:
        raise ValueError("Invalid ZIP archive") from None
    manifest=members.pop("manifest.json",None)
    if manifest is None:
        return [(selection or "default",filename(path),document(data)) for path,data in members.items()]
    try:
        obj=json.loads(manifest.decode("utf-8"),object_pairs_hook=unique_pairs)
    except (ValueError,UnicodeError):
        raise ValueError("Invalid ZIP manifest") from None
    if not isinstance(obj,dict) or set(obj)!={"schema_version","documents"} or type(obj["schema_version"]) is not int or obj["schema_version"]!=1 or not isinstance(obj["documents"],list):
        raise ValueError("Invalid ZIP manifest schema")
    result=[]
    for row in obj["documents"]:
        if not isinstance(row,dict) or set(row)!={"path","collection"}:
            raise ValueError("Invalid document manifest entry")
        path=row["path"]
        bits=safe_zip_path(path)
        collection=row["collection"]
        if not isinstance(collection,str) or not collection or selection is not None and selection!=collection or path not in members:
            raise ValueError("Unknown path, duplicate or conflicting collection assignment")
        result.append((collection,filename(bits[-1]),document(members.pop(path))))
    if members or not result:
        raise ValueError("Manifest must assign every document exactly once")
    return result


def requested(body):
    if not isinstance(body,dict) or set(body)-{"kind","collection","policy","files","zip","mirror"}:
        raise ValueError("Invalid preview request")
    kind=body.get("kind")
    selection=body.get("collection")
    if selection is not None and (not isinstance(selection,str) or not selection):
        raise ValueError("Invalid collection")
    policy=body.get("policy","update")
    if policy not in ("update","skip","reject"):
        raise ValueError("Invalid duplicate policy")
    mirror=body.get("mirror",False)
    if type(mirror) is not bool or kind!="sync" and mirror:
        raise ValueError("Invalid mirror option")
    if kind=="clear":
        if set(body)!={"kind","collection"} or selection is None:
            raise ValueError("Clear requires explicit collection")
        return kind,"update",False,[(selection,None,None)]
    if kind=="sync":
        if "files" in body or "zip" in body:
            raise ValueError("Unexpected upload")
        return kind,policy,mirror,[(selection or "default",None,None)]
    if kind=="zip":
        if "files" in body:
            raise ValueError("Unexpected files")
        rows=unpack(decode(body.get("zip"),MAX_TOTAL),selection)
    elif kind=="files":
        entries=body.get("files")
        if "zip" in body or not isinstance(entries,list) or not 1<=len(entries)<=MAX_FILES:
            raise ValueError("Invalid file list")
        rows=[]
        for row in entries:
            if not isinstance(row,dict) or set(row)!={"name","content"}:
                raise ValueError("Invalid file entry")
            rows.append((selection or "default",filename(row["name"]),document(decode(row["content"],MAX_DOC))))
    else:
        raise ValueError("Unknown preview kind")
    if not 1<=len(rows)<=MAX_FILES or sum(len(data) for _,_,data in rows)>MAX_TOTAL:
        raise ValueError("Upload limits exceeded")
    seen=set()
    for collection,name,_ in rows:
        key=(collection,name.casefold())
        if key in seen:
            raise ValueError("Duplicate document or case collision in upload")
        seen.add(key)
    return kind,policy,False,rows


def root_for(p,mode):
    root=Path(p.knowledge_bases[mode]["data_dir"])
    if root.is_symlink() or getattr(root,"is_junction",lambda:False)() or not root.is_dir() or root.resolve()!=root.absolute():
        raise ValueError("Unavailable or linked source directory")
    # Avoid arbitrary relative/server paths. Configuration is trusted, but
    # every access uses only its selected managed root and validated filename.
    return root


def source_state(p,mode):
    store=p.vector_stores[mode]
    root=root_for(p,mode)
    paths=store._list_data_files(root)
    if len(paths)>MAX_SOURCE_FILES or sum(x.stat().st_size for x in paths)>MAX_SOURCE_BYTES:
        raise ValueError("Source inventory exceeds limits")
    if any(x.stat().st_size>MAX_DOC for x in paths):
        raise ValueError("Existing source exceeds document limit")
    files={x.name:sha(x.read_bytes()) for x in paths}
    statuses=preview(store,root)
    all_names=set(files)|set(statuses)
    if len({x.casefold() for x in all_names})!=len(all_names):
        raise ValueError("Existing name collision")
    catalog=p.knowledge_bases[mode].get("catalog")
    objects=p.object_registry.objects(mode) if catalog else None
    version=sha(canonical([files,store.get_index_version(),store._index_config_hash(),p.knowledge_bases[mode]["collection"],catalog,objects]))
    return files,statuses,version


def build(p,body):
    kind,policy,mirror,rows=requested(body)
    by_collection={s["collection"]:m for m,s in p.knowledge_bases.items()}
    plan={}
    rejected=False
    for col,name,data in rows:
        mode=by_collection.get(col)
        if mode is None:
            raise ValueError("Unknown collection: "+col)
        if mode not in p.admin_modes or mode not in p.vector_stores or mode in getattr(p,"profile_errors",{}):
            raise ValueError("Collection is not writable or ready: "+col)
        if mode not in plan:
            files,statuses,version=source_state(p,mode)
            plan[mode]={"collection":col,"version":version,"files":files,"statuses":statuses,"items":[]}
        group=plan[mode]
        if kind=="clear":
            for doc in sorted(set(group["files"])|set(group["statuses"])):
                group["items"].append({"name":filename(doc),"status":"deleted","action":"delete","reason":"Explicit collection clear","data":None})
            continue
        if kind=="sync":
            staged_bytes=0
            staged_count=0
            for doc,status in group["statuses"].items():
                if status=="deleted":
                    group["items"].append({"name":filename(doc),"status":status,"action":"delete" if mirror else "skip","reason":"Missing from source","data":None})
                else:
                    data=None if status=="current" else document((root_for(p,mode)/filename(doc)).read_bytes())
                    if data is not None:
                        staged_bytes+=len(data)
                        staged_count+=1
                        if staged_bytes>MAX_TOTAL or staged_count>MAX_FILES:
                            raise ValueError("Too many changes; split synchronization")
                    group["items"].append({"name":doc,"status":status,"action":"skip" if status=="current" else "index","reason":"","data":data})
            continue
        text=data.decode("utf-8").removeprefix("\ufeff").replace("\r\n","\n").replace("\r","\n")
        if text.startswith("<!-- object\n"):
            raw=text[len("<!-- object\n"):].partition("\n-->")
            if not raw[1]:
                raise ValueError("Invalid object header")
            obj=json.loads(raw[0],object_pairs_hook=unique_pairs)
            if not isinstance(obj,dict) or "collection" in obj and obj["collection"]!=col or "mode" in obj and obj["mode"]!=mode:
                raise ValueError("Conflicting document metadata assignment")
        collision=next((x for x in set(group["files"])|set(group["statuses"]) if x.casefold()==name.casefold() and x!=name),None)
        if collision:
            status,action,reason="conflict","reject","Case-insensitive existing name collision"
            rejected=True
        else:
            exact=group["files"].get(name)==sha(data)
            indexed=group["statuses"].get(name)
            exists=name in group["files"] or indexed is not None
            if exact and indexed=="current":
                status,action,reason="current","skip","Identical and indexed"
            elif exists:
                status="changed"
                action="index" if exact or policy=="update" else policy
                reason="Existing document"
                rejected |= action=="reject"
            else:
                status,action,reason="new","index",""
        group["items"].append({"name":name,"status":status,"action":action,"reason":reason,"data":data})
    total=0
    count=0
    for mode,group in plan.items():
        catalog=p.knowledge_bases[mode].get("catalog")
        changed={i["name"] for i in group["items"] if i["action"] in ("index","delete")}
        if catalog:
            old=p.object_registry.objects(mode)
            if kind=="clear" and any(source not in changed for _,source in old):
                raise ValueError("Unidentified catalog source; repair before clear")
            new=[(obj,source) for obj,source in old if source not in changed]
        for i in group["items"]:
            if i["action"]=="index":
                total+=len(i["data"])
                count+=1
                text=i["data"].decode("utf-8").replace("\r\n","\n").replace("\r","\n")
                i["chunks"]=len(p.vector_stores[mode]._chunk_text(text))
                if not i["chunks"]:
                    raise ValueError("Document contains no indexable text")
                # The only optional embedded metadata already supported by the
                # kernel is the object header. If it declares assignment, validate it.
                if text.removeprefix("\ufeff").startswith("<!-- object\n"):
                    raw=text.removeprefix("\ufeff")[len("<!-- object\n"):].partition("\n-->")
                    if not raw[1]:
                        raise ValueError("Invalid object header")
                    obj=json.loads(raw[0],object_pairs_hook=unique_pairs)
                    if not isinstance(obj,dict) or "collection" in obj and obj["collection"]!=group["collection"] or "mode" in obj and obj["mode"]!=mode:
                        raise ValueError("Conflicting document metadata assignment")
                if catalog:
                    obj=read_object(text,catalog,i["name"])
                    if obj:
                        new.append((obj,i["name"]))
            elif i["action"]=="delete":
                count+=1
        if catalog:
            ids=[obj["object_id"] for obj,_ in new]
            if len(set(ids))!=len(ids):
                raise ValueError("Duplicate catalog object ID")
            group["objects"]=new
    if count>MAX_FILES or total>MAX_TOTAL:
        raise ValueError("Too many changes for one batch; split operation")
    return {"kind":kind,"mirror":mirror,"rejected":bool(rejected),"groups":plan}


def public(plan):
    return [{"collection":group["collection"],"mode":mode,**{k:v for k,v in item.items() if k!="data"}} for mode,group in plan["groups"].items() for item in group["items"]]
