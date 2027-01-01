"""실행 환경: 저장 경로, 설정/기록, ffmpeg·deno 준비, yt-dlp 자체 업데이트."""
import hashlib
import importlib
import importlib.metadata
import io
import json
import os
import re
import shutil
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = '디디디용 다운로더'
APP_VERSION = '1.0.0'

FROZEN = getattr(sys, 'frozen', False)
BUNDLE = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
# DDD_HOME은 테스트할 때 사용자 설정과 섞이지 않게 하려는 용도
HOME = Path(os.environ.get('DDD_HOME') or Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'DDDDownloader')
YTDLP_DIR = HOME / 'yt-dlp'


def _videos_dir():
    """윈도우 '동영상' 폴더. 다른 드라이브로 옮긴 경우까지 반영한다."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k:
            p = Path(os.path.expandvars(winreg.QueryValueEx(k, 'My Video')[0]))
            if p.is_dir():
                return p
    except OSError:
        pass
    return Path.home() / 'Videos'


class JsonStore:
    """임시 파일에 쓴 뒤 바꿔치기해서, 도중에 꺼져도 파일이 깨지지 않게 한다."""

    def __init__(self, name, defaults):
        self.path = HOME / name
        self.data = dict(defaults)
        self._lock = threading.Lock()
        try:
            loaded = json.loads(self.path.read_text('utf-8'))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass

    def save(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), 'utf-8')
            os.replace(tmp, self.path)

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v


settings = JsonStore('settings.json', {
    'folder': str(_videos_dir() / '디디디용'),
    'quality': 'best',
    'parallel': 2,
    'cookies': '',
    'thumbnail': False,
    'min_free_gb': 5,  # 저장 드라이브에 항상 남겨 둘 공간
})
history = JsonStore('history.json', {})  # 영상 키 -> 저장된 파일 경로


def free_space(path):
    """path가 있는 드라이브의 남은 용량(바이트). 알 수 없으면 None."""
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent  # 아직 만들지 않은 폴더일 수 있다
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


# ---------------------------------------------------------------- ffmpeg / deno

_tools_lock = threading.Lock()
_tools_dir = None


def tools_dir():
    """ffmpeg, ffprobe, deno가 들어 있는 폴더. exe에서는 첫 실행 때 한 번만 푼다."""
    global _tools_dir
    with _tools_lock:
        if _tools_dir:
            return _tools_dir
        if not FROZEN:
            _tools_dir = BUNDLE / 'build' / 'tools'
            return _tools_dir
        archive = BUNDLE / 'tools.zip'
        with zipfile.ZipFile(archive) as z:
            members = z.infolist()
            tag = hashlib.sha256(repr([(m.filename, m.CRC, m.file_size) for m in members]).encode()).hexdigest()[:12]
            dest = HOME / 'tools' / tag
            if not all((dest / m.filename).is_file() and (dest / m.filename).stat().st_size == m.file_size
                       for m in members):
                tmp = HOME / 'tools' / f'{tag}.{os.getpid()}.tmp'
                shutil.rmtree(tmp, ignore_errors=True)
                z.extractall(tmp)
                if dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                try:
                    os.replace(tmp, dest)
                except OSError:  # 동시에 켠 다른 창이 먼저 풀어 둔 경우
                    shutil.rmtree(tmp, ignore_errors=True)
                    if not (dest / 'ffmpeg.exe').is_file():
                        raise
        _tools_dir = dest
        return dest


# ---------------------------------------------------------------- yt-dlp 불러오기 / 업데이트

def _ver(v):
    return tuple(int(x) for x in re.findall(r'\d+', v or '0'))


def bundled_version():
    try:
        return importlib.metadata.version('yt-dlp')
    except importlib.metadata.PackageNotFoundError:
        return '0'


_import_lock = threading.Lock()
_ydl_module = None


def load_ytdlp():
    """업데이트로 받은 yt-dlp가 내장 버전보다 새것이면 그쪽을, 문제가 있으면 내장 버전을 쓴다."""
    global _ydl_module
    with _import_lock:
        if _ydl_module:
            return _ydl_module
        updated = None
        try:
            version = json.loads((YTDLP_DIR / 'current.json').read_text('utf-8'))['version']
            path = YTDLP_DIR / version
            if _ver(version) > _ver(bundled_version()) and (path / 'yt_dlp' / '__init__.py').is_file():
                updated = str(path)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if updated:
            sys.path.insert(0, updated)
            try:
                _ydl_module = _import_ytdlp()
                return _ydl_module
            except Exception:
                sys.path.remove(updated)
                for name in [m for m in sys.modules
                             if m.split('.')[0] in ('yt_dlp', 'yt_dlp_ejs') or m == 'extractors']:
                    del sys.modules[name]
                importlib.invalidate_caches()
        _ydl_module = _import_ytdlp()
        return _ydl_module


def _import_ytdlp():
    mod = importlib.import_module('yt_dlp')
    importlib.import_module('extractors')
    _patch_korean_dates()
    return mod


def _patch_korean_dates():
    """한국어 제목을 쓰면 '3개월 전'이 날짜로 해석되지 않으므로 영어 표현으로 바꿔 넘긴다."""
    try:
        from yt_dlp.extractor.youtube._base import YoutubeBaseInfoExtractor as Base
        original = Base._parse_time_text
    except (ImportError, AttributeError):
        return
    units = {'초': 'seconds', '분': 'minutes', '시간': 'hours', '일': 'days', '주': 'weeks', '개월': 'months', '년': 'years'}

    def patched(self, text, *args, **kwargs):
        m = re.search(r'(\d+)\s*(초|분|시간|일|주|개월|년)\s*전', text or '')
        return original(self, f'{m[1]} {units[m[2]]} ago' if m else text, *args, **kwargs)

    Base._parse_time_text = patched


def _get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _install_wheel(package, version, dest):
    meta = json.loads(_get(f'https://pypi.org/pypi/{package}/{version}/json'))
    wheel = next(u for u in meta['urls'] if u['packagetype'] == 'bdist_wheel')
    blob = _get(wheel['url'])
    if hashlib.sha256(blob).hexdigest() != wheel['digests']['sha256']:
        raise RuntimeError('내려받은 파일이 손상되었습니다. 다시 시도해 주세요.')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(dest)
    return meta


def update_ytdlp(force=False):
    """PyPI에서 최신 yt-dlp를 받는다. 새 버전 번호를, 이미 최신이면 None을 돌려준다."""
    latest = json.loads(_get('https://pypi.org/pypi/yt-dlp/json'))['info']['version']
    if not force and _ver(latest) <= _ver(load_ytdlp().version.__version__):
        return None
    tmp = YTDLP_DIR / f'{latest}.tmp'
    shutil.rmtree(tmp, ignore_errors=True)
    meta = _install_wheel('yt-dlp', latest, tmp)
    # 유튜브 해독 스크립트는 yt-dlp가 지정한 버전과 정확히 맞아야 한다
    for req in meta['info'].get('requires_dist') or []:
        m = re.match(r'yt-dlp-ejs==([\w.]+)', req)
        if m:
            _install_wheel('yt-dlp-ejs', m[1], tmp)
            break
    dest = YTDLP_DIR / latest
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    (YTDLP_DIR / 'current.json').write_text(json.dumps({'version': latest}), 'utf-8')
    return latest
