"""실행 환경: 저장 경로, 설정/기록, ffmpeg·deno 준비, yt-dlp 자체 업데이트."""
import ctypes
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
from ctypes import wintypes
from pathlib import Path

APP_NAME = '디디디용 다운로더'
APP_VERSION = '1.0.2'

FROZEN = getattr(sys, 'frozen', False)
BUNDLE = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
# DDD_HOME은 테스트할 때 사용자 설정과 섞이지 않게 하려는 용도
HOME = Path(os.environ.get('DDD_HOME') or Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'DDDDownloader')
YTDLP_DIR = HOME / 'yt-dlp'
# exe 옆이나 사용자 폴더에 놓인 yt-dlp 플러그인(파이썬 코드)을 자동으로 실행하지 않는다
os.environ['YTDLP_NO_PLUGINS'] = '1'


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
            loaded = json.loads(self.path.read_text('utf-8-sig'))  # 메모장으로 고치면 BOM이 붙기도 한다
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

    def put(self, k, v):
        """작업 스레드에서 값 하나를 바꾸고 바로 저장한다. v가 None이면 지운다."""
        with self._lock:
            if v is None:
                self.data.pop(k, None)
            else:
                self.data[k] = v
        try:
            self.save()
        except OSError:
            pass


settings = JsonStore('settings.json', {
    'folder': str(_videos_dir() / '디디디용'),
    'quality': 'best',
    'parallel': 2,
    'cookies': '',
    'thumbnail': False,
    'min_free_gb': 5,  # 저장 드라이브에 항상 남겨 둘 공간
})
history = JsonStore('history.json', {})  # 영상 키 -> 저장된 파일 경로
parts = JsonStore('parts.json', {})  # 받다 만 파일 -> 어떤 형식을 받던 중이었는지


def _sanitize():
    """직접 고쳤거나 깨진 설정 때문에 프로그램이 켜지지 않는 일이 없게, 이상한 값은 기본값으로 되돌린다."""
    s = settings.data
    try:
        s['parallel'] = min(max(int(s['parallel']), 1), 4)
    except (TypeError, ValueError, OverflowError):
        s['parallel'] = 2
    try:
        gb = float(s['min_free_gb'])
        s['min_free_gb'] = (int(gb) if gb == int(gb) else gb) if 0 < gb < 10 ** 6 else 5
    except (TypeError, ValueError, OverflowError):
        s['min_free_gb'] = 5
    if not isinstance(s['folder'], str) or not os.path.isabs(s['folder']):
        s['folder'] = str(_videos_dir() / '디디디용')
    for k, default in (('quality', 'best'), ('cookies', '')):
        if not isinstance(s[k], str):
            s[k] = default
    for store in (history, parts):
        store.data = {k: v for k, v in store.data.items() if isinstance(v, str)}


_sanitize()


def free_space(path):
    """path가 있는 드라이브의 남은 용량(바이트). 알 수 없으면 None."""
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent  # 아직 만들지 않은 폴더일 수 있다
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


# ---------------------------------------------------------------- 자식 프로세스

class _JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD),
                ('IoInfo', ctypes.c_uint64 * 6), ('ProcessMemoryLimit', ctypes.c_size_t),
                ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                ('PeakJobMemoryUsed', ctypes.c_size_t)]


_job_lock = threading.Lock()
_job = None


def tie_to_app(proc):
    """프로그램이 어떻게 끝나든 ffmpeg가 혼자 남아 계속 받지 않도록 함께 끝나게 묶는다."""
    global _job
    k32 = ctypes.WinDLL('kernel32')
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    with _job_lock:
        if _job is None:
            _job = k32.CreateJobObjectW(None, None)
            limits = _JobLimits(LimitFlags=0x2000)  # KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    k32.AssignProcessToJobObject(_job, int(proc._handle))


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


def _check_version(v):
    """버전 문자열은 폴더 이름으로 쓰이므로 숫자와 점만 허용한다."""
    if not re.fullmatch(r'\d+(\.\d+)+', str(v)):
        raise ValueError(f'이상한 버전 번호: {v!r}')
    return v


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
            path = YTDLP_DIR / _check_version(version)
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
    _patch_popen()
    _patch_sorter()
    return mod


def _patch_sorter():
    """yt-dlp는 '720p까지' 같은 형식 정렬 조건을 모든 작업이 함께 쓰는 곳에 적어 둔다.
    동시에 받으면 서로 덮어써 다른 화질이 골라질 수 있으므로 작업마다 따로 갖게 한다."""
    try:
        from yt_dlp.utils import FormatSorter
        init, shared = FormatSorter.__init__, FormatSorter.settings
    except (ImportError, AttributeError):
        return

    def patched(self, *args, **kwargs):
        self.settings = {k: dict(v) for k, v in shared.items()}
        init(self, *args, **kwargs)

    FormatSorter.__init__ = patched


def _patch_popen():
    """yt-dlp가 띄우는 ffmpeg·deno도 프로그램과 함께 끝나게 한다."""
    from yt_dlp.utils import Popen
    original = Popen.__init__

    def patched(self, *args, **kwargs):
        original(self, *args, **kwargs)
        tie_to_app(self)

    Popen.__init__ = patched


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


DOWNLOAD_LIMIT = 64 * 1024 ** 2


def _get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(DOWNLOAD_LIMIT + 1)
    if len(data) > DOWNLOAD_LIMIT:
        raise RuntimeError('내려받을 파일이 비정상적으로 큽니다.')
    return data


def _install_wheel(package, version, dest):
    meta = json.loads(_get(f'https://pypi.org/pypi/{package}/{version}/json'))
    wheel = next(u for u in meta['urls'] if u['packagetype'] == 'bdist_wheel')
    if not wheel['url'].startswith('https://files.pythonhosted.org/'):
        raise RuntimeError('알 수 없는 주소의 파일이라 설치하지 않았습니다.')
    blob = _get(wheel['url'])
    if hashlib.sha256(blob).hexdigest() != wheel['digests']['sha256']:
        raise RuntimeError('내려받은 파일이 손상되었습니다. 다시 시도해 주세요.')
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(dest)
    return meta


def update_ytdlp(force=False):
    """PyPI에서 최신 yt-dlp를 받는다. 새 버전 번호를, 이미 최신이면 None을 돌려준다."""
    latest = _check_version(json.loads(_get('https://pypi.org/pypi/yt-dlp/json'))['info']['version'])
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
    mark = YTDLP_DIR / 'current.tmp'
    mark.write_text(json.dumps({'version': latest}), 'utf-8')
    os.replace(mark, YTDLP_DIR / 'current.json')
    return latest
