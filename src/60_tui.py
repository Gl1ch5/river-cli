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
