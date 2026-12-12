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
