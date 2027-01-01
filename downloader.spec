# -*- mode: python -*-
import re
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

sys.path.insert(0, 'src')
from dllguard import NAMES

# 이 이름의 DLL은 exe 옆이 아니라 항상 윈도우 시스템 폴더에서 불러온다
manifest = ('<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">'
            + ''.join(f'<file name="{n}.dll" loadFrom="%SystemRoot%\\system32\\{n}.dll"/>' for n in NAMES) + '</assembly>')

datas, binaries, hidden = [], [], ['extractors']
for pkg in ('yt_dlp', 'yt_dlp_ejs'):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
datas += copy_metadata('yt-dlp') + [('build/tools.zip', '.'), ('assets/icon.ico', 'assets'),
                                     ('assets/arrow.png', 'assets')]
# 나중에 업데이트된 yt-dlp가 새로 쓸 수 있는 표준 라이브러리도 넣어 둔다
for pkg in ('asyncio', 'concurrent', 'ctypes', 'email', 'html', 'http', 'importlib', 'json', 'sqlite3', 'urllib', 'xml'):
    hidden += [m for m in collect_submodules(pkg) if '.test' not in m]
hidden += ['graphlib', 'netrc', 'optparse', 'plistlib', 'tomllib', 'uuid', 'wave', 'zoneinfo', 'secrets', 'statistics']

a = Analysis(['src/main.py'], pathex=['src'], datas=datas, binaries=binaries, hiddenimports=hidden,
             runtime_hooks=['src/dllguard.py'],
             excludes=['tkinter', 'PIL', 'setuptools', 'pip', 'PyInstaller', 'deno'])

# 쓰지 않는 Qt 부품을 빼서 크기를 줄인다
drop = re.compile(r'(opengl32sw|Qt6(Qml|Quick|Pdf|OpenGL|VirtualKeyboard|Svg|Test|Sql|DBus)\w*)\.dll$'
                  r'|PySide6[\\/]translations|platforminputcontexts|qpdf|qsvg', re.I)
a.binaries = [x for x in a.binaries if not drop.search(x[0])]
a.datas = [x for x in a.datas if not drop.search(x[0])]

# 실행 파일을 푸는 몇 초 동안 보여 줄 시작 화면
splash = Splash('assets/splash.png', binaries=a.binaries, datas=a.datas, always_on_top=False)

exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, splash, splash.binaries, name='디디디용 다운로더',
          icon='assets/icon.ico', console=False, upx=False, manifest=manifest)
