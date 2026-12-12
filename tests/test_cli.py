"""Contract tests against the delivered monofile, never an actual provider."""
import os, sys, hashlib, subprocess, tempfile, time, unittest, threading, json, zipfile, shutil
import importlib.util
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
base=Path(__file__).parent.parent.resolve()
script=base/'release/cli.py'
spec=importlib.util.spec_from_file_location('standalone',str(script))
cli=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=cli
spec.loader.exec_module(cli)
class Backend(BaseHTTPRequestHandler):
    def log_message(self,*a):
        pass
    def reply(self,status,data=None):
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        if self.path=='/state' and self.server.blob is not None:
            self.send_header("ETag",'"rev%d"'%self.server.rev)
        self.end_headers()
        if data is not None:
            self.wfile.write(data if isinstance(data,bytes) else json.dumps(data).encode())
    def do_GET(self):
        if self.path=='/state':
            if self.headers.get("Authorization")!="Bearer "+self.server.sync_key:
                return self.reply(403)
            return self.reply(200 if self.server.blob is not None else 404,self.server.blob)
        if self.path=='/v1/models':
            if self.headers.get("Authorization")!="Bearer "+self.server.key:
                return self.reply(401)
            return self.reply(200,dict(data=[{"id":"small"},{"id":"large"},{"id":"large"}]))
        return self.reply(404)
    def do_PUT(self):
        if self.path!='/state' or self.headers.get("Authorization")!="Bearer "+self.server.sync_key:
            return self.reply(401)
        if self.server.blob is None:
            if self.headers.get("If-None-Match")!="*":
                return self.reply(412)
        elif self.headers.get("If-Match")!='"rev%d"'%self.server.rev:
            return self.reply(412)
        self.server.blob=self.rfile.read(int(self.headers['Content-Length']))
        self.server.rev+=1
        self.reply(201)
    def do_POST(self):
        if self.path!='/v1/chat/completions' or self.headers.get("Authorization")!="Bearer "+self.server.key:
            return self.reply(401)
        q=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(q)
        msg={"role":"assistant"}
        if "tools" not in q:
            msg["content"]="Запуск тестов: python -m unittest."
        elif q["model"]=="plain":
            msg["content"]="No changes."
        elif q["messages"][-1]["role"]=="tool":
            msg["content"]="Создана страница. Тесты: python -m unittest."
        else:
            body="from pathlib import Path\nimport os\nassert not os.getenv('RIVER_KEY_LAB')\nPath('index.html').write_text('<p>ok</p>')\nprint('x'*20000)"
            msg.update(content=None,tool_calls=[dict(id="step-1",type="function",function=dict(name="code",arguments=json.dumps(dict(lang="python",code=body))))])
        self.reply(200,dict(choices=[dict(message=msg)],usage=dict(total_tokens=2)))

class Contract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Backend)
        cls.server.key='local-test-placeholder'
        cls.server.sync_key='local-sync-placeholder'
        cls.address='http://127.0.0.1:%s'%cls.server.server_port
        threading.Thread(target=cls.server.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.home=Path(self.t.name)/'river'
        self.work=Path(self.t.name)/'project'
        self.work.mkdir()
        self.server.blob=None
        self.server.requests=[]
        self.server.rev=0
        self.env=dict(os.environ,RIVER_HOME=str(self.home),RIVER_KEY_LAB=self.server.key,RIVER_SYNC_TOKEN=self.server.sync_key)
    def call(self,*args,ok=True,env=None):
        p=subprocess.run([sys.executable,str(script),'-C',str(self.work),*args],text=True,encoding="utf-8",capture_output=True,env=env or self.env,timeout=12)
        self.assertEqual(p.returncode,0 if ok else 1,(p.stdout,p.stderr))
        self.assertNotIn(self.server.key,p.stdout+p.stderr)
        return p.stdout+p.stderr
    def cmd(self,command,**kw):
        return self.call("--command",command,**kw)
    def config(self):
        self.cmd("/provider lab "+self.address+"/v1")
        self.cmd("/model small")
    def test_setup_and_discovery(self):
        self.config()
        names=self.cmd("/models")
        self.assertEqual(names.count("large"),1)
        self.assertIn("[x] small",names)
        self.assertNotIn("large",self.cmd("/models sm"))
        self.assertIn('401',self.cmd('/models',env=dict(self.env,RIVER_KEY_LAB="invalid"),ok=False))
        self.assertNotIn(self.server.key,(self.home/'config.json').read_text())
    def test_real_call_and_handoff(self):
        self.config()
        manual="Manual instructions.\r\nKeep these exact bytes.\r\n"
        path=self.work/'AGENTS.md'
        path.write_bytes(manual.encode())
        self.cmd('/set result 550')
        output=self.call("--ask","Build page.")
        self.assertIn('+ HTML  index.html',output)
        self.assertIn('страница',output)
        self.assertEqual((self.work/'index.html').read_text(),"<p>ok</p>")
        events=self.server.requests
        self.assertEqual(len(events),3)
        self.assertEqual(len(events[0]["tools"]),1)
        self.assertEqual(events[0]["tools"][0]["function"]["name"],"code")
        self.assertIn('Manual instructions.',events[0]["messages"][0]["content"])
        self.assertLessEqual(len(events[1]["messages"][-1]["content"]),550)
        self.assertEqual(json.loads(events[1]["messages"][-1]["content"])["exit"],0)
        self.assertNotIn("tools",events[2])
        self.assertTrue(path.read_bytes().startswith(manual.encode()))
        self.assertEqual(path.read_text().count(cli.START),1)
        self.assertIn("unittest",path.read_text())
        self.call("--ask","Build page.")
        self.assertEqual(len(self.server.requests),5)
        self.assertEqual(path.read_text().count(cli.START),1)
    def test_no_change_no_extra_steps(self):
        self.config()
        self.cmd('/model plain')
        self.assertIn("No changes",self.call("--ask","read only"))
        self.assertEqual(len(self.server.requests),1)
        self.assertFalse((self.work/"AGENTS.md").exists())
    def test_sync_and_conflict(self):
        self.config()
        self.cmd("/set theme ember")
        (self.work/"skill.md").write_text("Prefer concise docs")
        self.cmd("/skill add docs skill.md")
        remote=self.address+"/state"
        self.cmd("/sync push "+remote)
        self.assertNotIn(self.server.key.encode(),self.server.blob)
        self.assertNotIn(self.server.sync_key.encode(),self.server.blob)
        second=dict(self.env,RIVER_HOME=str(self.work/"other"))
        second.pop("RIVER_KEY_LAB",None)
        self.cmd("/sync pull "+remote,env=second)
        self.assertIn("docs",self.cmd("/skills",env=second))
        self.assertIn("small",self.cmd("/providers",env=second))
        self.assertIn("ember",self.cmd("/set",env=second))
        self.cmd("/set history 12")
        self.cmd("/sync push "+remote)
        self.cmd("/set history 15",env=second)
        self.cmd("/sync pull "+remote,env=second,ok=False)
        self.cmd("/sync push "+remote,env=second,ok=False)
        self.assertEqual(json.loads(self.server.blob)["settings"]["history"],12)
        self.assertEqual(json.loads((Path(second["RIVER_HOME"])/'config.json').read_text())["settings"]["history"],15)
        self.assertTrue(list(Path(second["RIVER_HOME"]).glob("incoming-*.json")))
    def test_verified_local_update(self):
        target=self.work/"copy.py"
        original=script.read_bytes()
        target.write_bytes(original)
        candidate=self.work/"update.py"
        data=original+b"\n# test-only local release\n"
        candidate.write_bytes(data)
        def run(sha):
            return subprocess.run([sys.executable,str(target),"--update",str(candidate),sha],capture_output=True,timeout=8).returncode
        self.assertEqual(run('0'*64),1)
        self.assertEqual(target.read_bytes(),original)
        self.assertEqual(run(hashlib.sha256(data).hexdigest()),0)
        self.assertEqual(target.read_bytes(),data)
        self.assertEqual((self.work/"copy.py.bak").read_bytes(),original)
    def test_labels_and_shell(self):
        events=[]
        sess=cli.Session(self.work,events.append,offline=True)
        if shutil.which("bash"):
            s,changed,rc=sess.one("bash","printf 'abc' > hello.txt")
            self.assertTrue(changed)
            self.assertEqual(rc,0)
            self.assertIn("+ TXT  hello.txt",s)
            self.assertIn("+abc",events[-1].detail)
        self.assertIn("+ HTML  index.html",self.call("--demo","--details"))
        self.assertFalse((self.work/"index.html").exists())
    def test_sanitization_and_cancel(self):
        path=self.work/"AGENTS.md"
        self.assertFalse(cli.update_notes(self.work,"token=private",[]))
        self.assertFalse(path.exists())
        self.assertNotIn("\x1b",cli.clean("\x1b[31mred\x1b[0m"))
        cancel=threading.Event()
        cancel.set()
        rc,_=cli.execute(self.work,"python","import time; time.sleep(20)",1,cancel)
        self.assertEqual(rc,124)
        with self.assertRaises(cli.Problem):
            cli.endpoint("http://example.org/v1")
    def test_picker_and_resize(self):
        old_root=cli.ROOT
        try:
            cli.ROOT=self.home
            ui=cli.Panel(self.work)
        finally:
            cli.ROOT=old_root
        ui.s.offline=True
        ui.s.config=cli.fresh()
        ui.s.add("tmp",self.address)
        ui.mode="models"
        ui.catalog=["large","small","third"]
        for key in [" ","down"," ","enter"]:
            ui.key(key)
        p=ui.s.config['providers']['tmp']
        self.assertEqual(p['models'],["large","small"])
        self.assertEqual(p['selected'],"small")
        for w,h in [(25,6),(44,12),(104,24)]:
            self.assertLessEqual(len(ui.render(w,h)),h)
        ui.mode="key"
        ui.line=cli.Line("masked-value")
        self.assertNotIn("masked-value",str(ui.render(88,22)))
    @unittest.skipIf(os.name=="nt","Linux/macOS PTY integration")
    def test_real_terminal(self):
        import pty,fcntl,termios,struct,select
        fd,slave=pty.openpty()
        try:
            p=subprocess.Popen([sys.executable,str(script),"-C",str(self.work)],env=self.env,stdin=slave,stdout=slave,stderr=slave)
            os.close(slave)
            seen=b""
            def wait_for(needle):
                nonlocal seen
                until=time.time()+5
                while time.time()<until:
                    if needle.encode() in seen:
                        return
                    if select.select([fd],[],[],.15)[0]:
                        seen+=os.read(fd,65536)
                self.fail((needle,seen[-700:]))
            wait_for("R I V E R")
            fcntl.ioctl(fd,termios.TIOCSWINSZ,struct.pack("HHHH",22,68,0,0))
            os.write(fd,b"/demo\r")
            wait_for("index.html")
            os.write(fd,b"\t")
            wait_for("from pathlib")
            os.write(fd,b"/quit\r")
            self.assertEqual(p.wait(timeout=4),0)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            os.close(fd)
    @unittest.skipIf(os.name=="nt","Linux/macOS PTY integration")
    def test_tui_provider_agent(self):
        import pty,select
        fd,slave=pty.openpty()
        try:
            environment=dict(self.env)
            environment.pop('RIVER_KEY_LAB')
            p=subprocess.Popen([sys.executable,str(script),"-C",str(self.work)],env=environment,stdin=slave,stdout=slave,stderr=slave)
            os.close(slave)
            seen=b""
            def wait_for(needle):
                nonlocal seen
                until=time.time()+6
                while time.time()<until:
                    if needle.encode() in seen:
                        return
                    if select.select([fd],[],[],.15)[0]:
                        seen+=os.read(fd,65536)
                self.fail((needle,seen[-700:]))
            wait_for('R I V E R')
            os.write(fd,('/provider\rlab\r'+self.address+'/v1\r'+self.server.key+'\r\r').encode())
            wait_for('отмечено')
            time.sleep(.15)
            os.write(fd,b' \x1b[B \r')
            wait_for('Сохранено моделей: 2')
            os.write(fd,b'Create an HTML file\r')
            wait_for('Создана страница')
            self.assertTrue((self.work/'index.html').exists())
            self.assertTrue((self.work/'AGENTS.md').exists())
            self.assertNotIn(self.server.key.encode(),seen)
            self.assertNotIn(self.server.key,(self.home/'config.json').read_text())
            self.assertEqual(self.server.requests[0]['model'],'small')
            os.write(fd,b'/quit\r')
            self.assertEqual(p.wait(timeout=4),0)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            os.close(fd)

    def test_reproducibility(self):
        rebuilt=self.work/"build"
        rebuilt.mkdir()
        shutil.copy(base/"build.py",rebuilt)
        shutil.copytree(base/"src",rebuilt/"src")
        subprocess.run([sys.executable,str(rebuilt/"build.py")],check=True,capture_output=True)
        self.assertEqual(script.read_bytes(),(rebuilt/"release/cli.py").read_bytes())

if __name__=="__main__":
    unittest.main()
