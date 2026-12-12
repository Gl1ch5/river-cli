#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# River CLI | standalone build


# --- 00_core.py ---
import argparse, ast, base64, codecs, contextlib, copy, dataclasses, difflib
import getpass, hashlib, hmac, json, os, queue, re, shlex, shutil, signal
import subprocess, sys, tempfile, threading, time, unicodedata
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

VERSION = "1.0.0"
ROOT = Path(os.environ.get("RIVER_HOME", str(Path.home()/".river-cli"))).expanduser().resolve()
DEFAULTS = dict(timeout=90, steps=20, result=2800, history=8, memory=True,
                theme="tide", animations=True, language="auto", max_files=12000)
RANGES = dict(timeout=(2,1800),steps=(1,80),result=(300,20000),history=(0,30),max_files=(100,100000))
ENUM = dict(theme=("tide","ember","mono"),language=("auto","ru","en"))
class Problem(Exception):
    pass

def compact(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),sort_keys=True)

def atomic(path, value, mode=0o600):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    data = value if isinstance(value,bytes) else value.encode("utf-8")
    fd,tmp=tempfile.mkstemp(prefix=".river-",dir=str(path.parent))
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp,mode)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def validate_name(name):
    if not isinstance(name,str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}",name):
        raise Problem("Имя: a–z, 0–9, - и _, без пробелов.")
    return name

def model_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,200}",value):
        raise Problem("Проверь ID модели.")
    return value

def clean(value):
    text=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]","",str(value))
    return "".join(ch if ch in "\n\t" or unicodedata.category(ch) not in ("Cc","Cs","Cf") else " " for ch in text).expandtabs(4)

def shorten(s,n):
    if len(s)<=n:
        return s
    return s[:n//3]+"\n… пропущено …\n"+s[-(n-n//3-16):]

def endpoint(url):
    if not isinstance(url,str) or not url or len(url)>1024 or any(c.isspace() for c in url):
        raise Problem("Некорректный адрес.")
    u=urllib.parse.urlsplit(url)
    local=u.hostname in ("localhost","127.0.0.1","::1")
    if (u.scheme!="https" and not (local and u.scheme=="http")) or not u.hostname or u.username is not None or u.query or u.fragment:
        raise Problem("Нужен HTTPS URL без паролей и параметров; HTTP только для localhost.")
    return url.rstrip("/")

def setting(k,v):
    if k not in DEFAULTS:
        raise Problem("Нет настройки "+k)
    if k in RANGES:
        a,b=RANGES[k]
        v=int(v)
        if not a<=v<=b:
            raise Problem(f"{k}: {a}…{b}")
    elif k in ENUM:
        if v not in ENUM[k]:
            raise Problem(k+": "+", ".join(ENUM[k]))
    else:
        if str(v).lower() not in ("true","false","on","off","1","0"):
            raise Problem("Нужно on или off.")
        v=str(v).lower() in ("true","on","1")
    return v

def fresh():
    return dict(schema=1,settings=DEFAULTS.copy(),providers={},active="",skills={})

def validate(doc):
    if not isinstance(doc,dict) or set(doc)!=set(fresh()) or doc["schema"]!=1:
        raise Problem("Неизвестный формат конфигурации.")
    c=fresh()
    for k,v in doc["settings"].items():
        c["settings"][k]=setting(k,v)
    for name,p in doc["providers"].items():
        if set(p)!={"url","models","selected"} or not isinstance(p["models"],list):
            raise Problem("Проверь провайдера "+name)
        models=list(dict.fromkeys(model_id(s) for s in p["models"]))
        if p["selected"] and p["selected"] not in models:
            raise Problem("Текущая модель отсутствует в списке.")
        c["providers"][validate_name(name)]=dict(url=endpoint(p["url"]),models=models,selected=p["selected"])
    if doc["active"] and doc["active"] not in c["providers"]:
        raise Problem("Неизвестный провайдер.")
    c["active"]=doc["active"]
    for k,v in doc["skills"].items():
        if not isinstance(v,str) or len(v)>24000:
            raise Problem("Навык слишком длинный.")
        c["skills"][validate_name(k)]=v
    return c

def read_doc(path,default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        raise Problem("Не читается JSON: "+path.name)

def save_doc(path,doc):
    atomic(path,json.dumps(doc,ensure_ascii=False,indent=2,sort_keys=True)+"\n")

def envname(name):
    return "RIVER_KEY_"+name.upper().replace("_","__").replace("-","_H")

def store_key(name,url,key):
    try:
        import keyring
        keyring.set_password("river-cli/"+digest(url.encode()),name,key)
    except Exception:
        raise Problem("Системный keyring недоступен. Используй "+envname(name)+" или ключ на сеанс.")

def secret_for(name,url):
    value=os.environ.get(envname(name))
    if value:
        return value
    try:
        import keyring
        return keyring.get_password("river-cli/"+digest(url.encode()),name) or ""
    except Exception:
        return ""

def hide(text,secrets=()):
    for val in secrets:
        if val:
            text=text.replace(val,"[скрыто]")
    text=re.sub(r"(?i)\b(Bearer\s+|sk-)[A-Za-z0-9_.:/+~-]{8,}","[скрыто]",text)
    return re.sub(r"(?i)\b((?:api[_-]?key|secret|token|password)\s*[:=]\s*)[^\s,;]+",r"\1[скрыто]",text)


# --- 10_network.py ---
class DirectOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*_):
        return None

def request(url,method="GET",body=None,headers=None,timeout=35,limit=4*1024*1024):
    req=urllib.request.Request(endpoint(url),data=body,headers={"User-Agent":"River/"+VERSION,**(headers or {})},method=method)
    try:
        with urllib.request.build_opener(DirectOnly()).open(req,timeout=timeout) as r:
            data=r.read(limit+1)
            if len(data)>limit:
                raise Problem("Ответ превышает лимит.")
            return r.status,data,r.headers
    except urllib.error.HTTPError as e:
        return e.code,b"",e.headers
    except (OSError,ValueError) as e:
        raise Problem("Не удалось подключиться: "+type(e).__name__)

def api(profile,key,resource,payload=None):
    heads={"Accept":"application/json","Content-Type":"application/json"}
    if key:
        heads["Authorization"]="Bearer "+key
    code,raw,_=request(profile["url"]+"/"+resource,
                        "POST" if payload is not None else "GET",
                        compact(payload).encode() if payload is not None else None,heads,timeout=120)
    if code not in (200,201):
        raise Problem(f"API HTTP {code} · проверь URL, доступ и модель")
    try:
        return json.loads(raw)
    except ValueError:
        raise Problem("Ответ провайдера не JSON.")

def discover(profile,key):
    doc=api(profile,key,"models")
    ids=sorted(set(model_id(row["id"]) for row in doc["data"] if isinstance(row,dict) and row.get("id")))
    if not ids:
        raise Problem("Пустой каталог. Используй /model ID.")
    return ids

def exchange(profile,key,messages,tool=True):
    query=dict(model=profile["selected"],messages=messages)
    if tool:
        query["tools"]=[CODE_MODE]
    doc=api(profile,key,"chat/completions",query)
    try:
        turn=doc["choices"][0]["message"]
        if turn.get("role","assistant")!="assistant" or not isinstance(turn.get("content") or "",str):
            raise ValueError()
        msg=dict(role="assistant",content=turn.get("content") or "")
        if turn.get("tool_calls"):
            msg["tool_calls"]=[{"id":x["id"],"type":"function","function":{
                "name":x["function"]["name"],"arguments":x["function"]["arguments"]}}
                for x in turn["tool_calls"]]
        return msg,doc.get("usage") or {}
    except (KeyError,ValueError,TypeError,IndexError):
        raise Problem("Нужен совместимый Chat Completions API с tools.")

def dav_headers():
    token=os.environ.get("RIVER_SYNC_TOKEN","")
    user=os.environ.get("RIVER_SYNC_USER","")
    if user:
        return {"Authorization":"Basic "+base64.b64encode((user+":"+token).encode()).decode()}
    return {"Authorization":"Bearer "+token} if token else {}

def sync_file(doc,url,action):
    """Explicit WebDAV compare-and-swap. No background transfers."""
    url=endpoint(url)
    if action not in ("push","pull","status"):
        raise Problem("/sync status|push|pull URL")
    heads=dav_headers()
    code,raw,meta=request(url,headers=heads)
    if code not in (200,404):
        raise Problem("WebDAV HTTP "+str(code))
    stamp=ROOT/("sync-"+digest(url.encode())[:20]+".json")
    state=read_doc(stamp,{})
    remote=validate(json.loads(raw)) if code==200 else None
    local_hash=digest(compact(doc).encode())
    remote_hash=digest(compact(remote).encode()) if remote else None
    etag=meta.get("ETag")
    if action=="status":
        if remote is None:
            return doc,"Пусто · первая отправка: /sync push URL"
        changed=[k for k in doc if doc[k]!=remote[k]]
        return doc,("Синхронно" if not changed else "Различаются: "+", ".join(changed))
    if remote_hash==local_hash:
        save_doc(stamp,{"hash":local_hash})
        return doc,"Без изменений"
    if action=="push":
        if remote is not None and (remote_hash!=state.get("hash") or not etag or etag.startswith("W/")):
            raise Problem("Конфликт или нет сильного ETag: сервер не изменён. Сначала сравни /sync status.")
        payload=compact(validate(doc))
        if hide(payload,[v for k,v in os.environ.items() if k.startswith("RIVER_KEY_") or k=="RIVER_SYNC_TOKEN"])!=payload:
            raise Problem("В данных есть возможный секрет; отправка отменена.")
        headers={**heads,"Content-Type":"application/json; charset=utf-8"}
        headers["If-Match" if remote else "If-None-Match"]=etag if remote else "*"
        status,_,_=request(url,"PUT",payload.encode(),headers)
        if status not in (200,201,204):
            raise Problem("Запись отклонена · WebDAV HTTP "+str(status))
        save_doc(stamp,{"hash":local_hash})
        return doc,"Отправлено: настройки, провайдеры, модели и навыки"
    if remote is None:
        raise Problem("На сервере нет файла.")
    if doc!=fresh() and local_hash!=state.get("hash"):
        snapshot=ROOT/("incoming-"+remote_hash[:12]+".json")
        save_doc(snapshot,remote)
        raise Problem("Локальная версия сохранена. Конфликт: входящая копия в "+str(snapshot))
    # Never silently rebind a local provider key to another endpoint.
    for name,p in remote['providers'].items():
        old=doc["providers"].get(name)
        if (old and old["url"]!=p["url"]) or (old is None and os.environ.get(envname(name))):
            raise Problem("Сначала локально проверь и добавь адрес провайдера "+name+".")
    save_doc(ROOT/("backup-"+local_hash[:12]+".json"),doc)
    save_doc(ROOT/"config.json",remote)
    save_doc(stamp,{"hash":remote_hash})
    return remote,"Загружено · локальная копия сохранена"

def replace_self(source,sha,target=None):
    if not re.fullmatch("[0-9a-fA-F]{64}",sha):
        raise Problem("Укажи доверенный SHA-256 отдельно от файла.")
    if "://" in source:
        code,data,_=request(source,limit=2_000_000)
        if code!=200:
            raise Problem("Некорректный ответ обновления.")
    else:
        data=Path(source).read_bytes()
    if not hmac.compare_digest(digest(data),sha.lower()):
        raise Problem("SHA-256 не совпадает. Обновление отменено.")
    if b"# River CLI | standalone build" not in data[:200]:
        raise Problem("Не сборка River.")
    compile(data,"cli.py","exec")
    target=Path(target or __file__).resolve()
    old=target.read_bytes()
    if old==data:
        return "Эта сборка уже установлена."
    mode=target.stat().st_mode & 0o777
    atomic(target.with_name(target.name+".bak"),old,mode)
    atomic(target,data,mode)
    return "Обновлено · перезапусти CLI. Резервная копия: "+target.name+".bak"


# --- 20_work.py ---
SKIP={".git",".hg",".svn",".venv","venv","__pycache__","node_modules",".mypy_cache",".pytest_cache",".cache",".tox",".river-cli",".idea"}
SENSITIVE=re.compile(r"(?i)(^\.env($|\.)|\.p12$|\.key$|\.pem$|^id_rsa|credentials\.json|^\.netrc$|^\.npmrc$|^\.pypirc$)")
def snapshot(work,limit):
    found={}
    budget=8*1024*1024
    for folder,dirs,files in os.walk(work,followlinks=False):
        root=Path(folder)
        dirs[:]=sorted(d for d in dirs if d not in SKIP and not (root/d).is_symlink() and (root/d)!=ROOT)
        for n in sorted(files):
            if SENSITIVE.search(n):
                continue
            p=root/n
            if len(found)>=limit:
                return found,True
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                st=p.stat()
                key=(st.st_mtime_ns,st.st_size,st.st_mode)
                content=None
                if st.st_size<=131072 and budget>=st.st_size:
                    data=p.read_bytes()
                    budget-=len(data)
                    key=(digest(data),st.st_mode)
                    if b"\x00" not in data:
                        content=data.decode("utf-8","replace")
                found[p.relative_to(work).as_posix()]=(key,content)
            except OSError:
                continue
    return found,False

def compare(a,b):
    edits=[]
    for f in sorted(set(a)|set(b)):
        if f in a and f in b and a[f][0]==b[f][0]:
            continue
        op="+" if f not in a else "-" if f not in b else "~"
        left=a.get(f,(0,""))[1]
        right=b.get(f,(0,""))[1]
        type_label=Path(f).suffix[1:].upper()[:12] or "FILE"
        detail="бинарный файл или превышен лимит предпросмотра"
        if left is not None and right is not None:
            detail=shorten("\n".join(difflib.unified_diff(left.splitlines(),right.splitlines(),fromfile=f,tofile=f,n=2,lineterm="")),5000)
        edits.append((op+" "+type_label+"  "+f,detail))
    return edits

def guess(code,lang):
    try:
        if lang=="python":
            node=ast.parse(code)
            return "Python · "+str(len(node.body))+" выраж."
        tokens=shlex.split(code,comments=True,posix=lang=="bash")
        if not tokens:
            return lang
        first=Path(tokens[0]).name.lower()
        label={"cat":"Чтение","type":"Чтение","rg":"Поиск","grep":"Поиск","ls":"Список","dir":"Список",
               "pytest":"Тесты","set-content":"Запись","tee":"Запись","npm":"npm","git":"Git"}.get(first,lang)
        if re.search(r"(^|[^<])>>?\s*[^&]",code):
            label="Перенаправление"
        return label+" · "+shorten(first,34)
    except (ValueError,SyntaxError):
        return lang

def command(lang,code):
    if lang=="python":
        return [sys.executable,"-X","utf8","-c",code]
    if lang=="bash":
        exe=shutil.which("bash")
        if exe:
            return [exe,"--noprofile","--norc","-c",code]
        raise Problem("Bash не найден. Используй python или powershell.")
    if lang=="powershell":
        exe=shutil.which("pwsh") or shutil.which("powershell")
        if exe:
            return [exe,"-NoLogo","-NoProfile","-NonInteractive","-Command",code]
        raise Problem("PowerShell не найден. Используй python или bash.")
    raise Problem("lang: python, bash или powershell")

def execute(work,lang,code,timeout,cancel):
    if not isinstance(code,str) or not code.strip() or len(code)>100000:
        raise Problem("Пустой или слишком длинный код.")
    env={k:v for k,v in os.environ.items() if not k.startswith(("RIVER_KEY_","RIVER_SYNC_")) and
         not re.search(r"(?i)(KEY|TOKEN|PASSWORD|SECRET|CREDENTIAL)",k)}
    env["PYTHONUTF8"]="1"
    with tempfile.TemporaryFile() as output:
        p=subprocess.Popen(command(lang,code),cwd=work,env=env,stdin=subprocess.DEVNULL,
                           stdout=output,stderr=subprocess.STDOUT,start_new_session=os.name!="nt",
                           creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
        start=time.monotonic()
        note=""
        try:
            while p.poll() is None:
                if cancel.wait(.08) or time.monotonic()-start>=timeout:
                    note="Прервано" if cancel.is_set() else "Лимит времени"
                    break
        finally:
            if p.poll() is None:
                with contextlib.suppress(OSError):
                    if os.name!="nt":
                        os.killpg(p.pid,signal.SIGKILL)
                    else:
                        p.kill()
                p.wait(timeout=5)
        size=output.seek(0,2)
        output.seek(0)
        if size>262144:
            raw=output.read(65536)
            output.seek(-196608,2)
            raw+=b"\n[...]\n"+output.read(196608)
        else:
            raw=output.read()
    return (124 if note else p.returncode),clean(raw.decode("utf-8","replace")+("\n"+note if note else "")).strip()

START="<!-- river:notes -->"
END="<!-- /river:notes -->"
def project_info(work):
    p=work/"AGENTS.md"
    if not p.is_file() or p.is_symlink():
        return ""
    return p.read_text(encoding="utf-8-sig",errors="replace")

def update_notes(work,note,secrets):
    p=work/"AGENTS.md"
    if p.is_symlink() or not isinstance(note,str):
        return False
    note=clean(note).strip()
    if not note or note.lower().strip(".") in ("none","skip","null","нет","-") or len(note)>700:
        return False
    if hide(note,secrets)!=note or "<!--" in note or "-----BEGIN" in note:
        return False
    old=p.read_bytes() if p.exists() else b""
    text=old.decode("utf-8")
    if text.count(START)!=text.count(END) or text.count(START)>1:
        return False
    block=START+"\n"+note+"\n"+END
    if START in text:
        if text.index(END)<text.index(START):
            return False
        new=text[:text.index(START)]+block+text[text.index(END)+len(END):]
    else:
        new=text+("\n\n" if text else "")+block+"\n"
    if new==text:
        return False
    atomic(p,new,p.stat().st_mode & 0o777 if p.exists() else 0o644)
    return True


# --- 30_agent.py ---
CODE_MODE={"type":"function","function":{
    "name":"code","description":"Run a script in the project; print only needed output.",
    "parameters":{"type":"object","properties":{
        "lang":{"type":"string","enum":["python","bash","powershell"]},"code":{"type":"string"}},
        "required":["lang","code"],"additionalProperties":False}}}

@dataclasses.dataclass
class Event:
    kind:str
    title:str
    detail:str=""
    failed:bool=False

class Session:
    def __init__(self,work,emit,offline=False):
        self.work=work.resolve()
        self.emit=emit
        self.offline=offline
        self.keys={}
        self.cancel=threading.Event()
        self.config=validate(read_doc(ROOT/"config.json",fresh())) if not offline else fresh()
        self.history=[]
        self.loaded=[]
        self.usage=0
        self.agents=project_info(self.work)

    def save(self):
        if not self.offline:
            save_doc(ROOT/"config.json",validate(self.config))

    @property
    def settings(self):
        return self.config["settings"]

    def current(self):
        name=self.config["active"]
        if not name:
            raise Problem("Сначала /provider имя https://адрес/v1 или /demo.")
        p=self.config["providers"][name]
        return p,self.keys.get((name,p["url"])) or secret_for(name,p["url"])

    def add(self,name,url,key="",savekey=False):
        name=validate_name(name)
        url=endpoint(url)
        providers=self.config["providers"]
        if name in providers and providers[name]["url"]!=url and os.environ.get(envname(name)):
            raise Problem("Для другого URL задай новое имя или убери прежний ключ из окружения.")
        if key and savekey:
            store_key(name,url,key)
        if key:
            self.keys[name,url]=key
        if name not in providers or providers[name]["url"]!=url:
            providers[name]=dict(url=url,models=[],selected="")
        self.config["active"]=name
        self.history.clear()
        self.save()

    def select(self,ids,selected=None):
        p,_=self.current()
        p["models"]=list(dict.fromkeys(model_id(s) for s in ids))
        p["selected"]=selected if selected in ids else (p["models"][0] if ids else "")
        self.history.clear()
        self.save()

    def one(self,lang,code,key=""):
        if self.cancel.is_set():
            raise Problem("Прервано.")
        redact=lambda s:hide(s,[key,*self.keys.values()])
        label=guess(code,lang)
        t=time.monotonic()
        before,truncated=snapshot(self.work,self.settings["max_files"])
        try:
            rc,out=execute(self.work,lang,code,self.settings["timeout"],self.cancel)
        except (Problem,OSError,ValueError) as e:
            rc,out=1,str(e)
        after,more=snapshot(self.work,self.settings["max_files"])
        edits=compare(before,after)
        out=redact(out)
        subtitle=f"{label}  ·  {time.monotonic()-t:.2f} с  ·  exit {rc}"
        self.emit(Event("code",clean(subtitle),redact("$ "+clean(code)+"\n"+out),rc!=0))
        for name,diff in edits[:60]:
            self.emit(Event("file",redact(clean(name)),redact(clean(diff))))
        if truncated or more or len(edits)>60:
            self.emit(Event("info","Список файлов ограничен."))
        limit=self.settings["result"]
        # Fit actual serialized size, including JSON escaping.
        data=dict(exit=rc,files=[redact(a)[:180] for a,b in edits[:20]],out="")
        if len(edits)>20 or more or truncated:
            data["partial"]=True
        while data["files"] and len(compact(data))>limit*0.55:
            data["partial"]=True
            data["files"].pop()
        size=max(32,limit-len(compact(data)))
        while True:
            data["out"]=shorten(out,size)
            summary=compact(data)
            if len(summary)<=limit or size<=32:
                break
            size=max(32,size*3//4)
        if len(summary)>limit:
            data["out"]="…"
            summary=compact(data)
        return summary,bool(edits),rc

    def ask(self,text):
        p,key=self.current()
        if not p["selected"]:
            raise Problem("Выбери модель через /models или /model ID.")
        self.agents=project_info(self.work)
        context=[]
        if self.agents:
            context.append("AGENTS.md\n"+shorten(self.agents,12000))
        for skill in self.loaded:
            context.append(self.config["skills"][skill])
        if self.settings["language"]!="auto":
            context.append("Language: "+self.settings["language"])
        # Exactly one tool. No planning prompt or tool inventory.
        msgs=([dict(role="system",content=hide("\n\n".join(context),[key]))] if context else [])
        msgs+=self.history+[dict(role="user",content=text)]
        changed=False
        for step in range(self.settings["steps"]):
            if self.cancel.is_set():
                raise Problem("Прервано.")
            msg,usage=exchange(p,key,msgs)
            self.usage+=int(usage.get("total_tokens",0) or 0)
            if self.cancel.is_set():
                raise Problem("Прервано.")
            calls=msg.get("tool_calls",[])
            if not calls:
                break
            msgs.append(msg)
            for call in calls:
                try:
                    fn=call["function"]
                    if fn["name"]!="code":
                        raise Problem("Only code is available.")
                    args=json.loads(fn["arguments"])
                    if not isinstance(args,dict) or not isinstance(args.get("code"),str):
                        raise Problem("Expected lang, code.")
                    summary,did,_=self.one(args.get("lang","python"),args["code"],key)
                    changed|=did
                except (ValueError,TypeError,Problem) as e:
                    summary=str(e)[:250]
                msgs.append(dict(role="tool",tool_call_id=call["id"],content=summary))
        else:
            raise Problem("Лимит шагов. /set steps N")
        answer=hide(clean(msg["content"]),[key])
        if not answer.strip():
            raise Problem("Провайдер не вернул ответ.")
        if changed and self.settings["memory"]:
            try:
                # A short, separate, tool-free request. Never overwrite manual text.
                old=project_info(self.work)
                memory=[dict(role="system",content=(
                    "Return only a replacement for the managed AGENTS.md notes, under 600 chars. "
                    "Keep durable project facts, commands and non-obvious constraints. "
                    "No secrets or task log. If no useful change return NONE.")),
                    dict(role="user",content=hide(shorten(old,2500)+"\nResult: "+shorten(answer,1600),[key]))]
                note,usage=exchange(p,key,memory,False)
                self.usage+=int(usage.get("total_tokens",0) or 0)
                if not self.cancel.is_set() and update_notes(self.work,note["content"],[key,*self.keys.values()]):
                    self.emit(Event("file","~ MD  AGENTS.md · передача контекста",note["content"]))
            except (Problem,OSError,ValueError):
                self.emit(Event("info","Не удалось обновить заметки. Ответ сохранён.",failed=True))
        if self.cancel.is_set():
            raise Problem("Прервано.")
        self.history.extend([dict(role="user",content=text),dict(role="assistant",content=answer)])
        self.history=self.history[-2*self.settings["history"]:] if self.settings["history"] else []
        self.emit(Event("reply",answer))
        return answer


# --- 40_console.py ---
# Wake: cell-width-aware, retained ANSI display + native platform inputs.
def cell_width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W","F") else 1

def cells(s):
    return sum(map(cell_width,s))

def cut(s,width):
    result=[]
    left=max(0,width)
    for ch in s:
        left-=cell_width(ch)
        if left<0:
            break
        result.append(ch)
    return "".join(result)

def wrap(s,width):
    for line in clean(s).split("\n"):
        if not line:
            yield ""
        while line:
            chunk=cut(line,max(2,width))
            yield chunk
            line=line[len(chunk):]

PALETTES={
    "tide":("38;2;232;237;242","38;2;116;151;168","38;2;79;216;184","38;2;255;181;98","38;2;246;115;111"),
    "ember":("38;2;250;233;221","38;2;180;145;137","38;2;255;155;114","38;2;251;207;116","38;2;238;108;142"),
    "mono":("0","2","1","1","7")
}
class Wake:
    def __init__(self):
        self.last=[]
        self.size=None
        self.pending=[]
        self.paste=False

    def __enter__(self):
        if os.name=="nt":
            import ctypes
            from ctypes import wintypes
            api=ctypes.windll.kernel32
            api.GetStdHandle.restype=wintypes.HANDLE
            api.GetConsoleMode.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
            api.SetConsoleMode.argtypes=[wintypes.HANDLE,wintypes.DWORD]
            handle=api.GetStdHandle(-11)
            mode=wintypes.DWORD()
            if not api.GetConsoleMode(handle,ctypes.byref(mode)) or not api.SetConsoleMode(handle,mode.value|4):
                raise Problem("Используй Windows Terminal или --plain.")
            self.restore=lambda:api.SetConsoleMode(handle,mode.value)
        else:
            import termios,tty
            fd=sys.stdin.fileno()
            old=termios.tcgetattr(fd)
            tty.setcbreak(fd)
            self.restore=lambda:termios.tcsetattr(fd,termios.TCSADRAIN,old)
            self.decoder=codecs.getincrementaldecoder("utf-8")("replace")
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[?2004h")
        sys.stdout.flush()
        return self

    def __exit__(self,*_):
        try:
            sys.stdout.write("\x1b[0m\x1b[?2004l\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        finally:
            self.restore()

    def screen(self):
        w,h=shutil.get_terminal_size((86,24))
        return max(3,w-1),max(2,h)

    def paint(self,rows,palette):
        width,height=self.screen()
        output=[]
        if (width,height)!=self.size:
            self.last=[]
            self.size=(width,height)
            output.append("\x1b[2J")
        new=[]
        for i in range(height):
            tone,line=rows[i] if i<len(rows) else (0,"")
            cell=(palette[tone],cut(clean(line).replace("\n"," "),width))
            if i>=len(self.last) or self.last[i]!=cell:
                output.append(f"\x1b[{i+1};1H\x1b[0;{cell[0]}m{cell[1]}\x1b[0m\x1b[K")
            new.append(cell)
        self.last=new
        if output:
            sys.stdout.write("".join(output))
            sys.stdout.flush()

    def key(self):
        if os.name=="nt":
            import msvcrt
            if not msvcrt.kbhit():
                time.sleep(.035)
                return ""
            key=msvcrt.getwch()
            if key in ("\x00","\xe0"):
                return {"H":"up","P":"down","M":"right","K":"left","G":"home","O":"end","S":"del","I":"pgup","Q":"pgdn"}.get(msvcrt.getwch(),"")
        else:
            import select
            if not self.pending:
                fd=sys.stdin.fileno()
                if not select.select([fd],[],[],.06)[0]:
                    return ""
                raw=os.read(fd,4096)
                if not raw:
                    raise EOFError
                if raw.endswith(b"\x1b") and select.select([fd],[],[],.015)[0]:
                    raw+=os.read(fd,128)
                self.pending.extend(self.decoder.decode(raw))
            if not self.pending:
                return ""
            key=self.pending.pop(0)
            if key=="\x1b" and self.pending and self.pending[0] in "[O":
                esc=self.pending.pop(0)
                while self.pending and len(esc)<15:
                    esc+=self.pending.pop(0)
                    if esc[-1].isalpha() or esc[-1]=="~":
                        break
                if esc=="[200~":
                    self.paste=True
                    return ""
                if esc=="[201~":
                    self.paste=False
                    return ""
                return {"[A":"up","[B":"down","[C":"right","[D":"left","[H":"home","[F":"end","[3~":"del","[5~":"pgup","[6~":"pgdn","OH":"home","OF":"end"}.get(esc,"")
            if self.paste and key in "\r\n\t":
                return " "
        return {"\r":"enter","\n":"enter","\x7f":"back","\x08":"back","\t":"tab","\x1b":"esc",
                "\x03":"interrupt","\x04":"eof","\x01":"home","\x05":"end","\x15":"clear"}.get(key,key if key.isprintable() else "")

class Line:
    def __init__(self,text=""):
        self.s=text
        self.pos=len(text)

    def feed(self,key):
        if key=="left": self.pos=max(0,self.pos-1)
        elif key=="right": self.pos=min(len(self.s),self.pos+1)
        elif key=="home": self.pos=0
        elif key=="end": self.pos=len(self.s)
        elif key=="back" and self.pos:
            self.s=self.s[:self.pos-1]+self.s[self.pos:]
            self.pos-=1
        elif key=="del": self.s=self.s[:self.pos]+self.s[self.pos+1:]
        elif key=="clear": self.s=""; self.pos=0
        elif len(key)==1 and key.isprintable() and len(self.s)<32000:
            self.s=self.s[:self.pos]+key+self.s[self.pos:]
            self.pos+=1

    def draw(self,width,secret=False):
        s="•"*len(self.s) if secret else self.s
        before=s[:self.pos]
        if cells(before)>=width-1:
            before="‹"+cut(before[::-1],max(1,width-3))[::-1]
        return cut(before+"▏"+s[self.pos:],width)


# --- 50_commands.py ---
HELP="""/provider             подключить API, ключ на сеанс или в хранилище
/providers            профили и выбранные модели
/use ИМЯ              сменить профиль
/models               найти модели и отметить несколько
/model ID             выбрать или добавить ID вручную
/set [параметр значение]   настройки и лимиты
/skill add ИМЯ ПУТЬ   сохранить навык из Markdown
/skill on|off ИМЯ     добавить или убрать из контекста
/skills               показать сохранённые навыки
/sync status|push|pull URL   WebDAV, явно и без ключей
/update ПУТЬ SHA256    заменить cli.py и оставить cli.py.bak
/new                  очистить историю и навыки сеанса
/demo                 встроенная проба без сети в отдельной папке
/quit                 выход"""

def demo(emit):
    with tempfile.TemporaryDirectory(prefix="river-demo-") as d:
        s=Session(Path(d),emit,offline=True)
        s.one("python","from pathlib import Path\npage = Path('index.html')\npage.write_text('<main>Привет</main>', encoding='utf-8')\nassert page.stat().st_size > 0\nprint('OK · index.html')")
        emit(Event("reply","Демо: создан и проверен index.html. Временная папка удаляется. Провайдер не использовался."))

def dispatch(s,text):
    if not text.startswith("/"):
        return s.ask(text)
    cmd,_,tail=text.partition(" ")
    tail=tail.strip()
    c=s.config
    def say(message):
        s.emit(Event("info",message))
    if cmd=="/help":
        say(HELP)
    elif cmd=="/demo":
        demo(s.emit)
    elif cmd=="/providers":
        say("\n".join(("● " if k==c["active"] else "○ ")+k+"   "+p["url"]+"   "+", ".join(p["models"]) for k,p in c["providers"].items()) or "/provider · добавить первый профиль")
    elif cmd=="/provider":
        name,_,url=tail.partition(" ")
        s.add(name,url)
        say(name+" · ключ из "+envname(name)+" или хранилища. /models")
    elif cmd=="/use":
        if tail not in c["providers"]:
            raise Problem("Профиль не найден. /providers")
        c["active"]=tail
        s.history.clear()
        s.save()
        say("Профиль: "+tail)
    elif cmd=="/model":
        p,_=s.current()
        s.select([*p["models"],model_id(tail)],tail)
        say("Модель: "+tail)
    elif cmd=="/models":
        p,key=s.current()
        ids=discover(p,key)
        say("\n".join(("[x] " if i in p["models"] else "[ ] ")+i for i in ids if tail.lower() in i.lower()) or "Нет совпадений")
    elif cmd=="/set":
        if not tail:
            say("\n".join(f"{k:<13} {v}" for k,v in c["settings"].items()))
        else:
            k,_,v=tail.partition(" ")
            c["settings"][k]=setting(k,v.strip())
            s.save()
            say(f"{k} = {c['settings'][k]}")
    elif cmd=="/skills":
        say("\n".join(("● " if k in s.loaded else "○ ")+k for k in c["skills"]) or "/skill add ИМЯ ПУТЬ")
    elif cmd=="/skill":
        action,_,args=tail.partition(" ")
        name,_,path=args.partition(" ")
        validate_name(name)
        if action=="add":
            path=(s.work/path.strip('"')).resolve()
            data=path.read_text(encoding="utf-8-sig")
            if len(data)>24000 or hide(data,list(s.keys.values()))!=data:
                raise Problem("Навык слишком длинный или содержит секрет.")
            c["skills"][name]=data
            s.save()
        elif name not in c["skills"]:
            raise Problem("Навык не найден.")
        elif action=="on":
            if name not in s.loaded:
                s.loaded.append(name)
        elif action=="off":
            if name in s.loaded:
                s.loaded.remove(name)
        elif action=="remove":
            if name in s.loaded:
                s.loaded.remove(name)
            del c["skills"][name]
            s.save()
        else:
            raise Problem("/skill add|on|off|remove ИМЯ")
        say("Навык: "+name+" · "+action)
    elif cmd=="/sync":
        action,_,url=tail.partition(" ")
        if action=="push" and any(v and v in compact(c) for v in s.keys.values()):
            raise Problem("Проверь данные: обнаружен секрет.")
        s.config,note=sync_file(c,url,action)
        if action=="pull":
            s.loaded.clear()
            s.history.clear()
        say(note)
    elif cmd=="/update":
        src,_,sha=tail.rpartition(" ")
        say(replace_self(src.strip('"'),sha))
    elif cmd=="/new":
        s.history.clear()
        s.loaded.clear()
        s.usage=0
        say("Новая сессия")
    else:
        raise Problem("Нет такой команды. /help")


# --- 60_tui.py ---
class Panel:
    def __init__(self,work):
        self.events=queue.Queue()
        self.s=Session(work,self.events.put)
        self.log=[]
        self.thread=None
        self.mode="home"
        self.line=Line()
        self.command_history=[]
        self.history_index=0
        self.offset=0
        self.expand=False
        self.draft={}
        self.index=0
        self.chosen=set()
        self.catalog=[]
        self.task=""
        self.running=True
        self.elapsed=0
        self.hint=""
        self.redraw=True
        self.last_frame=None

    def launch(self,label,run):
        self.task=label
        self.elapsed=time.monotonic()
        self.offset=0
        self.s.cancel.clear()
        def worker():
            try:
                run()
            except Exception as e:
                reason=str(e) if isinstance(e,(Problem,ValueError,OSError)) else type(e).__name__
                self.events.put(Event("error",clean(hide(reason,self.s.keys.values())),failed=True))
            finally:
                self.events.put(Event("done",""))
        self.thread=threading.Thread(target=worker,daemon=True)
        self.thread.start()

    def fetch(self):
        def run():
            p,key=self.s.current()
            ids=discover(p,key)
            self.catalog=list(dict.fromkeys([*p["models"],*ids]))
            self.chosen=set(p["models"])
            if not self.s.cancel.is_set():
                self.events.put(Event("picker",""))
        self.launch("Каталог моделей",run)

    def home(self):
        self.mode="home"
        self.line=Line()
        self.draft={}
        self.hint=""
        self.index=0

    def drain(self):
        while not self.events.empty():
            item=self.events.get_nowait()
            if item.kind=="done":
                self.thread=None
            elif item.kind=="picker":
                self.mode="models"
                self.index=0
                self.line=Line()
            else:
                self.log.append(item)
                del self.log[:-120]
            self.redraw=True

    def filtered(self):
        return [v for v in self.catalog if self.line.s.casefold() in v.casefold()]

    def render(self,w,h):
        c=self.s.config
        name=c["active"]
        m=c["providers"].get(name,{}).get("selected") or "без модели"
        rows=[(2,"  ≋  R I V E R     "+(" / "+self.s.work.name if w>40 else "")),
              (1,"  "+(name or "локально")+"  /  "+m+"   ·   "+str(self.s.usage)+" ток."), (1,"  "+"─"*max(0,w-4))]
        usable=max(4,w-6)
        body=[]
        footer="  /help   Tab подробности   PgUp/Dn   Ctrl+C стоп"
        prefix="  › "
        secret=False
        if self.mode=="models":
            matches=self.filtered()
            body+=[(0,"  Модели  ·  "+str(len(self.chosen))+" отмечено"),(1,"  Пробел: отметить  ·  Enter: сохранить")]
            room=max(1,h-10)
            start=max(0,self.index-room+1)
            for i,v in enumerate(matches[start:start+room],start):
                body.append((2 if i==self.index else 0,("  › " if i==self.index else "    ")+("■ " if v in self.chosen else "□ ")+v))
            if not matches:
                body.append((1,"  Ничего не найдено · Esc, затем /model ID"))
            prefix="  / "
            footer="  Фильтр   ↑↓ выбор   Esc отмена"
        elif self.mode!="home":
            steps={"name":("01 / 04  Название провайдера","Например: studio"),
                   "url":("02 / 04  Адрес API","Например: https://example.org/v1"),
                   "key":("03 / 04  Ключ API","Пусто: переменная окружения или локальный API"),
                   "keep":("04 / 04  Запомнить в системном keyring?","Enter: только на сеанс. Для сохранения введи y.")}
            title,desc=steps[self.mode]
            body.extend([(2,"  "+title),(0,"  "+desc),(4,"  "+self.hint)])
            secret=self.mode=="key"
            footer="  Enter продолжить   Esc отмена"
        else:
            if not self.log:
                body.extend([(0,"  Одна задача. Один инструмент."),(1,"  Code Mode   /   Python · Bash · PowerShell"),(1,"")])
                if name:
                    body.extend([(2,"  /models      выбор модели"),(0,"  /skills      навыки"),(0,"  /set         настройки")])
                else:
                    body.extend([(2,"  /provider    подключить модель"),(0,"  /demo        проба без ключа"),(0,"  /help        все команды")])
                body.extend([(1,""),(3,"  Локальный запуск без песочницы."),(1,"  Только для доверенного кода и API.")])
                if self.s.agents:
                    body.append((2,"  AGENTS.md · прочитан"))
            for item in self.log:
                icon,tone={"ask":("›",2),"code":("◆",3),"file":("·",2),"reply":("◉",0),"error":("!",4)}.get(item.kind,("·",1))
                if item.kind in ("ask","reply"):
                    body.append((1,""))
                for i,line in enumerate(wrap(item.title,usable)):
                    body.append((4 if item.failed else tone,("  "+icon+" " if not i else "    ")+line))
                if item.detail and self.expand:
                    for line in wrap(shorten(item.detail,16000),usable-2):
                        body.append((2 if line.startswith("+") else 4 if line.startswith("-") else 1,"    │ "+line))
            if self.thread:
                t=time.monotonic()-self.elapsed
                wheel="◜◝◞◟"[int(t*6)%4] if c["settings"]["animations"] else "·"
                footer=f"  {wheel}  {self.task}   {t:.1f} с    Esc остановить"
            elif self.offset:
                footer="  Прокрутка   PgDn вниз   Tab детали"
        if h<8 or w<26:
            return [(3,"  River · увеличь окно"),(2,self.line.draw(w,secret))]
        room=h-len(rows)-3
        self.offset=min(self.offset,max(0,len(body)-room))
        end=len(body)-self.offset
        visible=body[max(0,end-room):end] if self.mode=="home" else body[:room]
        rows.extend(visible)
        rows.extend([(0,"")]*(room-len(visible)))
        rows.append((1,"  "+"─"*max(0,w-4)))
        rows.append((2,prefix+self.line.draw(w-5,secret)))
        rows.append((1,footer))
        return rows

    def wizard(self):
        v=self.line.s.strip()
        try:
            if self.mode=="name":
                self.draft["name"]=validate_name(v)
                self.mode="url"
            elif self.mode=="url":
                self.draft["url"]=endpoint(v)
                self.mode="key"
            elif self.mode=="key":
                self.draft["key"]=v
                if v:
                    self.mode="keep"
                else:
                    self.s.add(**self.draft)
                    self.home()
                    self.fetch()
            elif self.mode=="keep":
                self.s.add(**self.draft,savekey=v.lower() in ("y","yes","да","д"))
                self.home()
                self.fetch()
            self.hint=""
            self.line=Line()
        except (Problem,OSError,ValueError) as e:
            self.hint=clean(str(e))

    def submit(self):
        text=self.line.s.strip()
        if not text:
            return
        self.line=Line()
        if text in ("/quit","/exit"):
            self.running=False
            return
        if text=="/provider":
            self.mode="name"
            return
        self.command_history.append(text)
        self.history_index=len(self.command_history)
        if text=="/models":
            self.fetch()
            return
        if text=="/new":
            self.log.clear()
        if not text.startswith("/"):
            self.log.append(Event("ask",text))
        self.launch(text.split()[0] if text.startswith("/") else "Code Mode",lambda:dispatch(self.s,text))

    def key(self,k):
        self.redraw=True
        if k in ("interrupt","eof","esc"):
            if self.thread:
                if self.s.cancel.is_set() and k in ("interrupt","eof"):
                    self.running=False
                    return
                self.s.cancel.set()
                self.task="Остановка · Ctrl+C выход"
            elif self.mode!="home" or self.line.s:
                self.home()
            elif k!="esc":
                self.running=False
            return
        if k=="tab" and self.mode=="home":
            self.expand=not self.expand
            self.offset=0
            return
        if k in ("pgup","pgdn") and self.mode=="home":
            self.offset=max(0,self.offset+(8 if k=="pgup" else -8))
            return
        if self.thread:
            return
        if self.mode=="models":
            found=self.filtered()
            if k in ("down","up"):
                self.index=max(0,min(self.index+(1 if k=="down" else -1),len(found)-1))
            elif k==" " and found:
                self.chosen.symmetric_difference_update([found[self.index]])
            elif k=="enter" and found:
                current=found[self.index]
                if not self.chosen:
                    self.chosen.add(current)
                self.s.select([v for v in self.catalog if v in self.chosen],current)
                self.log.append(Event("info","Сохранено моделей: "+str(len(self.chosen))))
                self.home()
            else:
                self.line.feed(k)
                self.index=0
        elif k=="enter":
            if self.mode=="home":
                self.submit()
            else:
                self.wizard()
        elif self.mode=="home" and k in ("up","down"):
            self.history_index=max(0,min(len(self.command_history),self.history_index+(1 if k=="down" else -1)))
            self.line=Line(self.command_history[self.history_index] if self.history_index<len(self.command_history) else "")
        else:
            self.line.feed(k)

    def run(self):
        with Wake() as ui:
            while self.running:
                try:
                    self.drain()
                    size=ui.screen()
                    stamp=(size,int(time.monotonic()*8) if self.thread else 0)
                    if self.redraw or self.last_frame!=stamp:
                        ui.paint(self.render(*size),PALETTES[self.s.settings["theme"]])
                        self.redraw=False
                        self.last_frame=stamp
                    key=ui.key()
                    if key:
                        self.key(key)
                except KeyboardInterrupt:
                    self.key("interrupt")
                except EOFError:
                    self.s.cancel.set()
                    break


# --- 90_main.py ---
def main(argv=None):
    parser=argparse.ArgumentParser(description="River · Code Mode в одном файле. Выполняет код локально без песочницы: используй только доверенные проекты и провайдеры.")
    parser.add_argument("--version",action="version",version=VERSION)
    parser.add_argument("-C","--project",type=Path,default=Path.cwd(),help="рабочая директория")
    parser.add_argument("--plain",action="store_true",help="без ANSI")
    parser.add_argument("--details",action="store_true",help="команды и изменения в plain-режиме")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--demo",action="store_true",help="временная папка, без сети")
    group.add_argument("--ask",help="один запрос")
    group.add_argument("--command",help="одна /команда")
    group.add_argument("--connect",nargs=2,metavar=("NAME","BASE_URL"),help="запросить ключ без эха, сохранить в системном keyring")
    group.add_argument("--update",nargs=2,metavar=("FILE_OR_URL","SHA256"))
    args=parser.parse_args(argv)
    def emit(event):
        print(clean(event.title),flush=True)
        if event.detail and args.details:
            print(clean(event.detail),flush=True)
    if args.demo:
        demo(emit)
        return
    if args.update:
        print(replace_self(*args.update))
        return
    if not args.project.is_dir():
        raise Problem("Папка не существует.")
    session=Session(args.project,emit)
    if args.connect:
        if not sys.stdin.isatty():
            raise Problem("--connect требует терминал; в автоматизации используй переменную окружения.")
        key=getpass.getpass("Ключ: ")
        session.add(*args.connect,key=key,savekey=bool(key))
        print("Подключено. /models")
    elif args.command:
        if not args.command.startswith("/"):
            raise Problem("Используй --ask для задач, --command для /команд.")
        dispatch(session,args.command)
    elif args.ask:
        session.ask(args.ask)
    elif not args.plain and sys.stdin.isatty() and sys.stdout.isatty():
        Panel(args.project).run()
    else:
        if sys.stdin.isatty():
            print("River  /  /help · локальное выполнение без песочницы")
        while True:
            try:
                line=input("› " if sys.stdin.isatty() else "").strip()
                if line in ("/exit","/quit"):
                    return
                if line:
                    dispatch(session,line)
            except EOFError:
                return
            except (Problem,OSError,ValueError) as e:
                if not sys.stdin.isatty():
                    raise
                print(clean(str(e)),file=sys.stderr)

if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (Problem,OSError,ValueError,TypeError,KeyError,SyntaxError) as exc:
        print("River · "+clean(hide(str(exc))),file=sys.stderr)
        raise SystemExit(1)
