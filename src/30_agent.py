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
