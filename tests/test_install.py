"""Install into disposable homes. No system package command is executed."""
from pathlib import Path
import tempfile,unittest,os,sys,subprocess,shutil
BASE=Path(__file__).resolve().parents[1]
@unittest.skipUnless(os.name=="posix","POSIX installer checks")
class Install(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)/"User's папка"
        self.home.mkdir()
        self.launcher=self.home/".local/bin/river"
        self.script=self.home/".local/share/river-cli/cli.py"
        self.env={"HOME":str(self.home),"PATH":str(Path(sys.executable).parent)+":/usr/bin:/bin","SHELL":"/bin/bash","LANG":"C.UTF-8"}
        self.shell=shutil.which("sh")
    def install(self,*flags,success=True,base=BASE):
        p=subprocess.run([self.shell,str(base/"install.sh"),*flags],cwd=self.home,env=self.env,text=True,capture_output=True,timeout=12)
        self.assertEqual(p.returncode==0,success,p.stdout+p.stderr)
        return p
    def test_install_demo_and_second_run(self):
        self.install("--no-python-install")
        first=(self.home/".bashrc").read_bytes()
        self.install("--no-python-install")
        self.assertEqual(first,(self.home/".bashrc").read_bytes())
        self.assertEqual(first.count(b"# River CLI | user PATH"),1)
        self.assertEqual(self.script.read_bytes(),(BASE/"release/cli.py").read_bytes())
        proc=subprocess.run([self.shell,"-c",'. "$HOME/.profile"; . "$HOME/.bashrc"; . "$HOME/.profile"; echo "$PATH"; command -v river; river --demo --details'],text=True,env=self.env,capture_output=True,check=True)
        self.assertEqual(proc.stdout.splitlines()[0].split(":").count(str(self.launcher.parent)),1)
        self.assertEqual(proc.stdout.splitlines()[1],str(self.launcher))
        self.assertIn("+ HTML  index.html",proc.stdout)
    def test_no_path(self):
        self.install("--no-path","--no-python-install")
        self.assertTrue(self.launcher.is_file())
        self.assertFalse((self.home/".profile").exists())
        self.assertFalse((self.home/".bashrc").exists())
    def test_unrelated_file(self):
        self.launcher.parent.mkdir(parents=True)
        self.launcher.write_text("someone else's command")
        self.install("--no-python-install",success=False)
        self.assertEqual(self.launcher.read_text(),"someone else's command")
        self.assertFalse(self.script.exists())
    def test_modified_archive(self):
        scratch=self.home/"downloads"
        (scratch/"release").mkdir(parents=True)
        for name in ("install.sh","release/SHA256.txt"):
            shutil.copyfile(BASE/name,scratch/name)
        (scratch/"release/cli.py").write_text("print('damaged')")
        self.install("--no-python-install",success=False,base=scratch)
        self.assertFalse(self.launcher.exists())
    def test_package_manager_dispatch_mock(self):
        for manager,termux,expected in [
            ("pkg",True,"install -y python"),
            ("apt-get",False,"install -y python3"),
            ("dnf",False,"install -y python3"),
            ("yum",False,"install -y python3"),
            ("pacman",False,"-S --needed --noconfirm python"),
            ("apk",False,"add python3"),
            ("zypper",False,"--non-interactive install python3")]:
            with self.subTest(manager=manager):
                bin=self.home/manager
                bin.mkdir()
                for util in ("dirname","id","sh"):
                    (bin/util).symlink_to(shutil.which(util))
                sudo=bin/"sudo"
                sudo.write_text("#!"+self.shell+"\n"+'exec "$@"\n')
                sudo.chmod(0o755)
                wrapper=bin/manager
                wrapper.write_text("#!"+self.shell+"\n"+'echo "$*" > "$HOME/args"\nexit 19\n')
                wrapper.chmod(0o755)
                self.env["PATH"]=str(bin)
                self.env["TERMUX_VERSION"]="mock" if termux else ""
                proc=self.install(success=False)
                self.assertEqual(proc.returncode,19)
                self.assertEqual((self.home/"args").read_text().strip(),expected)
    def test_missing_python_without_auto(self):
        missing=self.home/"path"
        missing.mkdir()
        (missing/"dirname").symlink_to(shutil.which("dirname"))
        self.env["PATH"]=str(missing)
        p=self.install("--no-python-install",success=False)
        self.assertIn("Python 3.10+ required",p.stderr)

if __name__=="__main__":
    unittest.main()
