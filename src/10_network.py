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
