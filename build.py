"""exe 빌드.  실행: .venv\\Scripts\\python build.py

build/tools 에 ffmpeg.exe, ffprobe.exe(와 필요한 dll), deno.exe 가 있어야 한다.
"""
import sys
import zipfile
import zlib
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / 'build' / 'tools'
NAME = '디디디용 다운로더'


def pack_tools():
    """실행할 때마다 풀지 않도록 도구를 zip 하나로 묶는다. 프로그램이 첫 실행 때 한 번만 푼다."""
    files = sorted(p for p in TOOLS.iterdir() if p.is_file())
    for need in ('ffmpeg.exe', 'ffprobe.exe', 'deno.exe'):
        if need not in [p.name for p in files]:
            sys.exit(f'build/tools 에 {need} 이(가) 없습니다.')
    out = ROOT / 'build' / 'tools.zip'
    if out.exists():  # 내용이 모두 같을 때만 다시 쓴다. 수정 시각만 보면 옛 ffmpeg가 들어갈 수 있다.
        with zipfile.ZipFile(out) as z:
            if [(m.filename, m.CRC) for m in z.infolist()] == [(p.name, zlib.crc32(p.read_bytes())) for p in files]:
                return out
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in files:
            z.write(p, p.name)
    return out


if __name__ == '__main__':
    exe = ROOT / 'dist' / f'{NAME}.exe'
    try:
        exe.unlink(missing_ok=True)
    except PermissionError:
        sys.exit('디디디용 다운로더가 실행 중입니다. 프로그램을 끄고 다시 빌드하세요.')
    pack_tools()
    PyInstaller.__main__.run([
        str(ROOT / 'downloader.spec'), '--noconfirm',
        '--distpath', str(ROOT / 'dist'), '--workpath', str(ROOT / 'build' / 'work'),
    ])
    print(f'완성: {exe} ({exe.stat().st_size / 1e6:.0f} MB)')
