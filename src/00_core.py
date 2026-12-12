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
