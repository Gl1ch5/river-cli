"""Generate one readable Python file and two reproducible ZIP packages."""
from pathlib import Path
from hashlib import sha256
import zipfile

base=Path(__file__).resolve().parent
release=base/'release'
release.mkdir(exist_ok=True)
parts=sorted((base/'src').glob('*.py'))
target=release/'cli.py'
content='#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n# River CLI | standalone build\n'
for part in parts:
    content+='\n\n# --- '+part.name+' ---\n'+part.read_text(encoding='utf-8').rstrip()+'\n'
compile(content, 'cli.py', 'exec')
target.write_bytes(content.encode('utf-8'))
target.chmod(0o755)
checksum=release/'SHA256.txt'
sha=sha256(target.read_bytes()).hexdigest()
checksum.write_bytes((sha+'  cli.py\n').encode())
common=[base/'README.md',base/'docs/guide.md',base/'install.ps1',base/'install.sh',target,checksum]
source=common+[base/'build.py',base/'AGENTS.md',base/'.gitignore',base/'.gitattributes',*parts,*sorted((base/'tests').glob('*.py'))]
for filename,files in [('River-Install.zip',common),('River-Source.zip',source)]:
    if not all(p.is_file() for p in files):
        continue  # building just cli.py from a minimal source tree
    with zipfile.ZipFile(release/filename,'w') as z:
        for path in files:
            info=zipfile.ZipInfo('river/'+path.relative_to(base).as_posix(),(2026,1,1,0,0,0))
            info.external_attr=(0o100755 if path==target or path.name=='install.sh' else 0o100644)<<16
            z.writestr(info,path.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    print(filename,sha256((release/filename).read_bytes()).hexdigest())
print("cli.py",sha)
