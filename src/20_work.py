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
