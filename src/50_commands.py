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
