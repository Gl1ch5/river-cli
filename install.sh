#!/bin/sh
# River CLI | Linux + Termux | POSIX sh
set -eu
umask 077
die() { printf 'river: %s\n' "$*" >&2; exit 1; }
path_update=yes
get_python=yes
for arg do
    case "$arg" in
        --no-path) path_update=no ;;
        --no-python-install) get_python=no ;;
        --help|-h) echo 'sh install.sh [--no-path] [--no-python-install]'; exit 0 ;;
        *) die "unknown argument: $arg" ;;
    esac
done
[ -n "$HOME" ] || die 'HOME is required'
case "$HOME" in /*) ;; *) die 'HOME must be absolute' ;; esac
case "$HOME" in *:*) die 'HOME must not contain a colon' ;; esac
base=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
[ -f "$base/release/cli.py" ] && [ -f "$base/release/SHA256.txt" ] || die 'Unpack the complete archive first, including release/.'
is_termux=no
case "${PREFIX:-}" in */com.termux/files/usr) is_termux=yes ;; esac
if [ -n "${TERMUX_VERSION:-}" ]; then is_termux=yes; fi
find_python() {
    for name in python3 python python3.14 python3.13 python3.12 python3.11 python3.10; do
        if command -v "$name" >/dev/null 2>&1 && "$name" -I -c 'import sys; sys.exit(sys.version_info < (3,10))' >/dev/null 2>&1; then
            py=$(command -v "$name")
            return 0
        fi
    done
    return 1
}
install_python() {
    if [ "$is_termux" = yes ]; then
        command -v pkg >/dev/null 2>&1 || die 'Termux pkg not found'
        pkg install -y python
        return
    fi
    if command -v apt-get >/dev/null 2>&1; then
        set -- apt-get install -y python3
    elif command -v dnf >/dev/null 2>&1; then
        set -- dnf install -y python3
    elif command -v yum >/dev/null 2>&1; then
        set -- yum install -y python3
    elif command -v pacman >/dev/null 2>&1; then
        set -- pacman -S --needed --noconfirm python
    elif command -v apk >/dev/null 2>&1; then
        set -- apk add python3
    elif command -v zypper >/dev/null 2>&1; then
        set -- zypper --non-interactive install python3
    else
        die 'Install Python 3.10+ and re-run. No supported package manager found.'
    fi
    printf 'Missing Python 3.10+. System package command: %s\n' "$*"
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        die 'Have the system administrator install Python 3.10+ and re-run as yourself.'
    fi
}
if ! find_python; then
    [ "$get_python" = yes ] || die 'Python 3.10+ required (--no-python-install)'
    install_python
    find_python || die 'Distribution Python is too old or unavailable. Install Python 3.10+ manually.'
fi
# Use the actual POSIX shell path. Termux does not normally have /bin/sh.
shell=$(command -v sh)
case "$shell" in /*) ;; *) die 'No absolute path to sh' ;; esac
"$py" -I - "$base" "$shell" "$path_update" <<'PY'
from pathlib import Path
import os, sys, shlex, tempfile, hashlib, subprocess
source, shell, edit_path = sys.argv[1:]
src = Path(source) / "release"
app = Path.home() / ".local/share/river-cli"
bindir = Path.home() / ".local/bin"
target, launcher = app / "cli.py", bindir / "river"
body = (src / "cli.py").read_bytes()
sha = (src / "SHA256.txt").read_text(encoding="ascii").split()[0]
if hashlib.sha256(body).hexdigest() != sha:
    sys.exit("river: SHA-256 mismatch; nothing installed")
compile(body, "cli.py", "exec")
if any(c in shell for c in "\r\n \t") or len(shell)>120:
    sys.exit("river: invalid shell path")
wrapper = ("#!" + shell + "\n# River CLI launcher\nexec " +
           shlex.quote(sys.executable) + " -X utf8 " +
           shlex.quote(str(target)) + ' "$@"\n').encode()
for folder in [app, bindir]:
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
for path,mark in [(target, b"# River CLI | standalone build"), (launcher, b"# River CLI launcher")]:
    if path.is_symlink() or (path.exists() and (not path.is_file() or mark not in path.read_bytes()[:200])):
        sys.exit(f"river: refusing to replace unrelated file: {path}")
def put(path,data):
    if path.exists() and path.read_bytes()==data:
        path.chmod(0o755)
        return
    handle, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(handle,"wb") as stream:
            stream.write(data)
        os.chmod(tmp,0o755)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
put(target,body)
put(launcher,wrapper)
version = subprocess.check_output([str(launcher),"--version"],text=True).strip()
print("River "+version+"  "+str(launcher))
if edit_path=="yes":
    marker="# River CLI | user PATH"
    line='case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'
    profiles=[".profile",".bashrc"]
    home=Path.home()
    if (home/".bash_profile").exists():
        profiles.append(".bash_profile")
    if os.environ.get("SHELL","").endswith("zsh") or (home/".zshrc").exists():
        profiles.append(".zshrc")
    for filename in profiles:
        path=home/filename
        if path.is_symlink():
            print(f"Skipped symlink {path}: add ~/.local/bin manually.")
            continue
        if path.exists() and marker in path.read_text(errors="replace"):
            continue
        with path.open("a",encoding="utf-8") as f:
            f.write("\n"+marker+"\n"+line+"\n")
    print("New terminal: river --demo --details")
print('Current shell: "$HOME/.local/bin/river" --demo --details')
PY
