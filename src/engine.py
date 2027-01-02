"""목록 조회와 다운로드. GUI와 무관하게 동작한다."""
import datetime as dt
import gc
import http.client
import io
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import runtime

CHZZK_ID = '798e100206987b59805cfb75f927e965'
X_HANDLE = 'DDDDragon_'
CHZZK_API = 'https://api.chzzk.naver.com/service'
LIVE_URL = f'https://chzzk.naver.com/live/{CHZZK_ID}'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# key: (이름, 저장 폴더, 홈페이지, {탭 이름: 탭 키})
SOURCES = {
    'main': ('유튜브 메인채널', '유튜브 메인채널', 'https://www.youtube.com/channel/UCmNurVU0rTyYqU4W4N0Mbgg',
             {'동영상': 'videos', '쇼츠': 'shorts', '라이브': 'streams'}),
    'archive': ('유튜브 다시보기', '유튜브 다시보기', 'https://www.youtube.com/channel/UCZznqq0-ZBvtel1ieA8f35g',
                {'다시보기': 'videos'}),
    'chzzk': ('치지직', '치지직', f'https://chzzk.naver.com/{CHZZK_ID}',
              {'다시보기': 'videos', '클립': 'clips'}),
}

# 붙여넣을 수 있는 사이트. 그 밖의 주소는 yt-dlp 범용 추출기가 무엇이든 받아 오므로 막는다.
HOSTS = ('youtube.com', 'youtu.be', 'chzzk.naver.com', 'x.com', 'twitter.com')

QUALITIES = {
    'best': '최고 화질',
    '1080': '1080p (호환성 좋은 MP4)',
    '720': '720p',
    '480': '480p (없으면 720p)',
    'mp3': '음원만 (MP3)',
    'm4a': '음원만 (M4A, 원본 음질)',
}


class Cancelled(Exception):
    pass


class DiskLow(Exception):
    """저장 공간이 모자라 멈춰야 한다. need는 이 작업을 마치는 데 더 필요한 바이트."""

    def __init__(self, free, need=0):
        super().__init__('저장 공간 부족')
        self.free, self.need = free, need


def reserve():
    return int(float(runtime.settings['min_free_gb']) * 1024 ** 3)


def check_disk(path, need=0):
    """받고 나서도 설정한 여유 공간이 남는지 확인한다."""
    free = runtime.free_space(path)
    if free is not None and free - need < reserve():
        raise DiskLow(free, need)


_claims = {}  # 진행 중인 작업 -> 마치는 데 더 필요한 바이트
_claims_lock = threading.Lock()


def claim(job, path, need):
    """동시에 받는 작업들의 몫까지 합쳐 공간이 충분한지 본다. 그래야 둘 다 중간에 막히지 않고 하나라도 끝난다."""
    with _claims_lock:
        _claims.pop(id(job), None)
        free = runtime.free_space(path)
        if free is not None and free - need - sum(_claims.values()) < reserve():
            raise DiskLow(free, need)
        _claims[id(job)] = need


def hold(job, need):
    with _claims_lock:
        _claims[id(job)] = need


def release(job):
    with _claims_lock:
        _claims.pop(id(job), None)


def claimed():
    with _claims_lock:
        return sum(_claims.values())


@dataclass
class Video:
    key: str
    url: str
    title: str
    date: str = ''
    duration: int | None = None
    thumb: str = ''
    note: str = ''


@dataclass
class Job:
    url: str
    title: str
    folder: str
    quality: str
    key: str = ''
    live: bool = False
    state: str = 'wait'  # wait / run / pause(공간 부족) / done / fail / cancel
    text: str = '대기 중'
    percent: float = 0.0
    path: str = ''
    cancel: bool = field(default=False, repr=False)
    need: int = 0  # 공간 부족으로 멈췄을 때, 마치는 데 더 필요한 바이트
    low_disk: bool = False  # 공간 부족 때문에 녹화를 일찍 끝냈는지
    go: bool = False  # 공간이 생겨 이어받기로 한 작업(다른 작업이 멈춰 있어도 시작한다)
    auto_live: bool = False  # 영상으로 넣었지만 방송 중이라 녹화로 바꾼 작업
    note: str = ''  # '완료' 대신 보여 줄 설명


# ---------------------------------------------------------------- yt-dlp 공통

class _Logger:
    def __init__(self):
        self.errors = []

    def debug(self, msg):
        pass

    info = warning = debug

    def error(self, msg):
        self.errors.append(msg)


def read_cookies(path):
    """메모장 등으로 저장해 인코딩이 바뀐 쿠키 파일도 읽는다."""
    raw = Path(path).read_bytes()
    text = raw.decode('utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig', 'replace')
    return '# Netscape HTTP Cookie File\n' + text.replace('\r\n', '\n')  # 첫 줄 표시가 빠진 파일도 읽히게 한다


def count_cookies(path):
    """쓸 수 있는 쿠키 개수. 형식이 잘못됐으면 0."""
    runtime.load_ytdlp()
    from yt_dlp.cookies import YoutubeDLCookieJar
    jar = YoutubeDLCookieJar(io.StringIO(read_cookies(path)))
    try:
        jar.load()
    except Exception:
        return 0
    return len(jar)


def make_ydl(params=None):
    yt_dlp = runtime.load_ytdlp()
    import extractors
    tools = runtime.tools_dir()
    opts = {
        'quiet': True, 'noprogress': True, 'no_color': True, 'logger': _Logger(),
        'ffmpeg_location': str(tools),
        'js_runtimes': {'deno': {'path': str(tools / 'deno.exe')}},
        'extractor_args': {'youtube': {'lang': ['ko']}, 'youtubetab': {'approximate_date': ['']}},
        'allowed_extractors': [r'youtube.*', r'ddd:chzzk:.*', r'chzzk:.*', r'twitter.*'],
        'socket_timeout': 20, 'retries': 10, 'fragment_retries': 10, 'extractor_retries': 3,
        # 조각이 빠진 채로 '완료'되면 깨진 영상이 남으므로 반드시 오류로 처리한다
        'skip_unavailable_fragments': False,
        'cachedir': str(runtime.HOME / 'cache'),
    }
    cookies = runtime.settings['cookies']
    if cookies and os.path.isfile(cookies):
        # yt-dlp는 끝날 때 쿠키 파일을 덮어쓰므로 원본 대신 메모리 사본을 넘긴다
        opts['cookiefile'] = io.StringIO(read_cookies(cookies))
    opts.update(params or {})
    ydl = yt_dlp.YoutubeDL(opts, auto_init=False)
    ydl.add_info_extractor(extractors.DddChzzkVideoIE())
    ydl.add_info_extractor(extractors.DddChzzkClipIE())
    ydl.add_default_info_extractors()
    return ydl


def settings_cookie_lost():
    path = runtime.settings['cookies']
    return bool(path) and not os.path.isfile(path)


def friendly_error(e):
    """자주 나는 오류를 한국어로 바꾼다."""
    msg = re.sub(r'\x1b\[[\d;]*m', '', str(e)).strip()
    low = msg.lower()
    lost = settings_cookie_lost()
    table = [
        (('netscape format', 'cookieloaderror', 'cookies file must be'), '쿠키 파일을 읽지 못했습니다. 설정에서 해제하거나 다시 등록해 주세요.'),
        (('no space left', 'errno 28'), '저장할 디스크 공간이 부족합니다.'),
        (('private video', 'video is private'), '비공개 영상입니다.'),
        (('members-only', 'join this channel', 'members on level'), '채널 멤버십 전용 영상입니다. 가입한 계정의 쿠키 파일을 설정에 등록해 주세요.'),
        (('confirm you’re not a bot', "confirm you're not a bot"), '유튜브가 로그인 확인을 요구합니다. 잠시 후 다시 시도하거나 설정에 쿠키 파일을 등록해 주세요.'),
        (('confirm your age', 'age-restricted', 'nsfw tweet'), '연령 제한 콘텐츠입니다. 설정에 쿠키 파일을 등록해 주세요.'),
        (('premieres in', 'live event will begin', 'not currently live', 'is not live'), '아직 시작하지 않았거나 방송 중이 아닙니다.'),
        (('video unavailable', 'has been removed', 'no longer available', 'removed by the uploader'), '삭제되었거나 볼 수 없는 영상입니다.'),
        (('unsupported url',), '지원하지 않는 링크입니다.'),
        (('getaddrinfo', 'timed out', 'connection', 'unable to connect'), '인터넷 연결이 불안정합니다. 다시 시도해 주세요.'),
        (('http error 429', 'too many requests'), '요청이 너무 많아 잠시 차단되었습니다. 몇 분 뒤 다시 시도해 주세요.'),
        (('http error 403',), '사이트가 다운로드를 거부했습니다. 설정에서 yt-dlp 업데이트를 해 보세요.'),
    ]
    for keys, text in table:
        if any(k in low for k in keys):
            return text + (' (등록했던 쿠키 파일을 찾을 수 없습니다.)' if lost and '쿠키' in text else '')
    msg = re.sub(r'^ERROR:\s*', '', msg)
    msg = re.sub(r'^\[[\w:.+-]+\]\s*(?:[\w-]+:\s*)?', '', msg)
    return msg.split('; please report')[0][:300] or type(e).__name__


# ---------------------------------------------------------------- 목록

def _api(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    for wait in (1, 3, None):  # 클립은 수백 번 나눠 읽으므로 한 번 끊겼다고 전체를 포기하지 않는다
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)['content']
        except (OSError, ValueError, http.client.HTTPException) as e:
            code = getattr(e, 'code', 500)
            if wait is None or (400 <= code < 500 and code != 429):
                raise
            time.sleep(wait)


def iter_videos(source, tab):
    """영상 목록을 최신순으로 하나씩 내보낸다."""
    return _iter_chzzk(tab) if source == 'chzzk' else _iter_youtube(SOURCES[source][2], tab)


def _iter_youtube(channel, tab):
    with make_ydl({'extract_flat': True, 'skip_download': True}) as ydl:
        info = ydl.extract_info(f'{channel}/{tab}', download=False, process=False)
        for e in (info or {}).get('entries') or []:
            if not e or not e.get('id'):
                continue
            title = e.get('title') or e['id']
            # 다시보기 채널은 제목에 방송 날짜가 들어 있다: [ 26.10.30 ]
            m = re.match(r'\[\s*(\d\d)\.(\d\d)\.(\d\d)\s*\]', title)
            if m:
                date = f'20{m[1]}-{m[2]}-{m[3]}'
            elif e.get('timestamp'):
                date = dt.datetime.fromtimestamp(e['timestamp']).strftime('약 %Y-%m')
            else:
                date = ''
            note = ''
            if e.get('availability') in ('subscriber_only', 'premium_only'):
                note = '멤버십 전용'
            elif e.get('live_status') == 'is_upcoming':
                note = '공개 예정'
            elif e.get('live_status') == 'is_live':
                note = '방송 중'
            yield Video(
                key=f'youtube:{e["id"]}', url=f'https://www.youtube.com/watch?v={e["id"]}', title=title,
                date=date, duration=e.get('duration') and int(e['duration']),
                thumb=f'https://i.ytimg.com/vi/{e["id"]}/mqdefault.jpg', note=note)


def _iter_chzzk(tab):
    base = f'{CHZZK_API}/v1/channels/{CHZZK_ID}'
    if tab == 'videos':
        page = 0
        while True:
            c = _api(f'{base}/videos?sortType=LATEST&pagingType=PAGE&page={page}&size=30')
            for v in c['data']:
                yield Video(
                    key=f'chzzk:{v["videoNo"]}', url=f'https://chzzk.naver.com/video/{v["videoNo"]}',
                    title=v['videoTitle'], date=v['publishDate'][:10], duration=v.get('duration'),
                    thumb=v.get('thumbnailImageUrl') or '', note='성인 인증 필요' if v.get('adult') else '')
            page += 1
            if page >= c['totalPages'] or not c['data']:
                return
    cursor = ''
    while True:
        c = _api(f'{base}/clips?orderType=RECENT&size=50{cursor}')
        for v in c['data']:
            yield Video(
                key=f'chzzkclip:{v["clipUID"]}', url=f'https://chzzk.naver.com/clips/{v["clipUID"]}',
                title=v['clipTitle'], date=v['createdDate'][:10], duration=v.get('duration'),
                thumb=v.get('thumbnailImageUrl') or '', note='성인 인증 필요' if v.get('adult') else '')
        nxt = (c.get('page') or {}).get('next')
        if not nxt or not c['data']:
            return
        cursor = '&' + urllib.parse.urlencode({k: v for k, v in nxt.items() if v is not None})


def live_title():
    """치지직에서 방송 중이면 방송 제목, 아니면 None."""
    c = _api(f'{CHZZK_API}/v3/channels/{CHZZK_ID}/live-detail') or {}
    return (c.get('liveTitle') or '방송 중') if c.get('status') == 'OPEN' else None


def parse_links(text):
    """붙여넣은 글에서 링크만 순서대로, 중복 없이 꺼낸다."""
    found = re.findall(r'https?://[^\s<>"\']+', text)
    return list(dict.fromkeys(u.rstrip('.,)]') for u in found))


def host_in(url, names):
    try:
        host = (urllib.parse.urlparse(url).hostname or '').lower()
    except ValueError:
        return False
    return any(host == n or host.endswith('.' + n) for n in names)


def job_from_link(url, quality):
    def on(*names):
        return host_in(url, names)

    if on('youtube.com', 'youtu.be'):
        folder = '유튜브 링크'
    elif on('chzzk.naver.com'):
        folder = '치지직'
    elif on('x.com', 'twitter.com'):
        folder = 'X'
    else:
        folder = '기타'
    return Job(url=url, title=url, folder=folder, quality=quality,
               live=on('chzzk.naver.com') and '/live/' in url)


# ---------------------------------------------------------------- 다운로드

# 치지직은 1080p·720p·144p만, 유튜브 일부 영상은 720p·360p만 준다. 480p가 없다고 더 낮은 화질로 내려가지 않고
# 바로 위 화질을 받도록, 앞의 조건부터 차례로 맞는 형식을 찾는다. 맞는 것이 없으면 있는 것 중에서 고른다.
WANTED = {
    '480': ('[width>=800][width<=900]',  # 854x480. 위아래가 짧은 영화 비율(854x358)도 480p다
            '[width>=400][height>=400]'),  # 세로 영상(480x854), 4:3(640x480), 480p가 없으면 720p
    '720': ('[height>=480]',),
}


def _pick(quality, form):
    return '/'.join(form.format(cond) for cond in (*WANTED.get(quality, ()), ''))


def _format_opts(quality):
    if quality in ('mp3', 'm4a'):
        pp = {'key': 'FFmpegExtractAudio', 'preferredcodec': quality}
        if quality == 'mp3':
            pp['preferredquality'] = '320'
        return {'format': 'ba[ext=m4a]/ba/b' if quality == 'm4a' else 'ba/b', 'postprocessors': [pp]}
    opts = {'format': _pick(quality, 'bv*{0}+ba/b{0}'), 'merge_output_format': 'mp4'}
    # lang(원래 음성)을 br보다 앞에 둔다. 비트레이트부터 보면 AI 더빙이 원래 음성보다 높을 때 더빙이 골라진다.
    # quality는 음량을 압축한 음성(drc)을 뒤로 미룬다.
    if quality == 'best':
        opts['format_sort'] = ['res', 'fps', 'hdr:12', 'source', 'vcodec', 'lang', 'quality', 'br']
    else:
        # res는 짧은 변 기준이라 세로 쇼츠에도 맞는다. 편집기·플레이어 호환을 위해 H.264/AAC 우선
        opts['format_sort'] = [f'res:{quality}', 'fps', 'vcodec:h264', 'lang', 'acodec:aac', 'source']
    return opts


DATE = '%(timestamp+32400>%Y-%m-%d,upload_date>%Y-%m-%d,release_date>%Y-%m-%d|날짜미상)s'  # 한국 시간


def _safe(name, limit=100):
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', '_', name).strip(' .')
    return name[:limit].strip(' .') or '제목없음'


def _unique(path):
    """같은 이름이 이미 있으면 번호를 붙인다."""
    n, out = 2, path
    while out.exists():
        out = path.with_name(f'{path.stem} ({n}){path.suffix}')
        n += 1
    return out


def size_text(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f}{unit}' if unit in ('B', 'KB') else f'{n:.1f}{unit}'
        n /= 1024


def time_text(s):
    s = int(s or 0)
    return f'{s // 3600}:{s % 3600 // 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}'


def run_job(job, notify):
    """작업 하나를 끝까지 수행한다. notify()는 job의 내용이 바뀔 때마다 불린다."""
    job.state, job.text, job.percent = 'run', '정보 확인 중', 0.0
    job.go, job.note = False, ''
    notify()
    try:
        if job.cancel:
            raise Cancelled
        if drive_missing():
            raise RuntimeError(NO_DRIVE)
        check_disk(runtime.settings['folder'])
        target = Path(runtime.settings['folder']) / job.folder
        target.mkdir(parents=True, exist_ok=True)
        job.path = (_record_live if job.live else _download)(job, target, notify)
        job.percent = 100.0
        result = 'done', '공간이 부족해 여기까지만 녹화함' if job.low_disk else job.note or '완료'
    except Cancelled:
        result = 'cancel', '취소됨'
    except Exception as e:
        result = _failure(job, e)
    # yt-dlp는 중단될 때 받던 파일을 닫지 않는다. 열린 채로 두면 이어받기를 마친 뒤 이름을 바꾸지 못하므로
    # (WinError 32) 상태를 알리기 전에, 즉 누군가 다시 시작하기 전에 정리해서 닫는다.
    gc.collect()
    release(job)
    job.state, job.text = result
    notify()


NO_DRIVE = '저장 드라이브를 찾을 수 없습니다. 연결을 확인하거나 저장 폴더를 바꿔 주세요.'


def drive_missing():
    return not os.path.exists(Path(runtime.settings['folder']).anchor)


def _failure(job, e):
    """오류를 (상태, 설명)으로 바꾼다."""
    if job.cancel:
        return 'cancel', '취소됨'
    if drive_missing():
        return 'fail', NO_DRIVE
    if not isinstance(e, DiskLow):
        if not re.search(r'errno 28|no space left|winerror 112', str(e), re.I):
            return 'fail', friendly_error(e)
        free = runtime.free_space(runtime.settings['folder'])
        if free is not None and free >= reserve():
            # 저장 드라이브에는 공간이 있으므로 기다려도 풀리지 않는다. 일시중단하면 끝없이 재시도하게 된다.
            return 'fail', ('파일을 쓰지 못했습니다. 저장 드라이브가 FAT32 형식이면 4GB가 넘는 파일을 담을 수 없고, '
                            'C: 드라이브가 가득 차도 이 오류가 납니다.')
    job.low_disk = True
    job.need = getattr(e, 'need', 0)
    free = getattr(e, 'free', None) or runtime.free_space(runtime.settings['folder']) or 0
    # 방송은 나중에 이어받을 수 없으므로 일시중단이 아니라 실패로 알린다
    return ('fail' if job.live else 'pause'), f'저장 공간 부족 (남은 공간 {size_text(free)}' + (
        f', {size_text(job.need)} 더 필요)' if job.need else ')')


def _download(job, target, notify):
    if not host_in(job.url, HOSTS):
        raise RuntimeError('유튜브, 치지직, X 링크만 받을 수 있습니다.')
    yt_dlp = runtime.load_ytdlp()
    from yt_dlp.extractor.youtube import YoutubeTabIE
    from yt_dlp.postprocessor import PostProcessor
    url = job.url
    # 재생목록에서 재생하던 영상의 주소(watch?v=...&list=...)는 그 영상 하나만 받는다
    vid = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get('v', [''])[0]
    if host_in(url, ('youtube.com',)) and re.fullmatch(r'[\w-]{11}', vid):
        url = f'https://www.youtube.com/watch?v={vid}'
    if YoutubeTabIE.suitable(url):
        raise RuntimeError('채널·재생목록 링크는 한 번에 받을 수 없습니다. 영상 링크를 넣어 주세요.')

    is_x = re.match(r'https?://(?:\w+\.)?(?:x|twitter)\.com/.+/status/(\d+)', job.url)
    last, disk_at, low, live, sizes = [0.0], [0.0], [], [], {}

    def check():
        if job.cancel:
            raise yt_dlp.utils.DownloadCancelled('취소됨')

    def on_progress(d):
        check()
        info = d.get('info_dict') or {}
        if info.get('title'):
            job.title = info['title']
        if d['status'] == 'downloading' and time.monotonic() - disk_at[0] >= 1:
            disk_at[0] = time.monotonic()
            # 전체 크기를 정확히 알 때는 다 들어갈지까지 미리 본다(추정치는 초반에 크게 틀려서 쓰지 않는다)
            total = d.get('total_bytes') or info.get('filesize') or 0
            need = max(total - (d.get('downloaded_bytes') or 0), 0)
            if total and 'none' in (info.get('vcodec'), info.get('acodec')) and job.quality not in ('mp3', 'm4a'):
                sizes[d.get('filename')] = total
                need += sum(sizes.values())  # 영상·음성을 합칠 때 같은 크기의 파일이 하나 더 생긴다
            try:
                claim(job, target, need)
            except DiskLow as e:
                low.append(e)
                raise yt_dlp.utils.DownloadCancelled('저장 공간 부족') from None
        if d['status'] != 'downloading' or time.monotonic() - last[0] < 0.25:
            return
        last[0] = time.monotonic()
        done = d.get('downloaded_bytes') or 0
        total = d.get('total_bytes') or info.get('filesize') or d.get('total_bytes_estimate') or 0
        job.percent = min(done / total * 100, 100) if total else 0
        part = ''
        if info.get('vcodec') == 'none':
            part = '음성 '
        elif info.get('acodec') == 'none':
            part = '영상 '
        bits = [f'{part}{size_text(done)}' + (f' / {size_text(total)}' if total else '')]
        if d.get('speed'):
            bits.append(f'{size_text(d["speed"])}/s')
        if d.get('eta'):
            bits.append(f'{time_text(d["eta"])} 남음')
        job.text = ' · '.join(bits)
        notify()

    def on_post(d):
        if d['status'] == 'started' and d['postprocessor'] in ('Merger', 'ExtractAudio'):
            job.percent = 100
            job.text = '영상·음성 합치는 중' if d['postprocessor'] == 'Merger' else '음원 변환 중'
            notify()

    def on_match(info, *, incomplete=False):
        check()
        # X 글에 적힌 외부 링크(트위치 등)까지 따라가서 받지 않는다
        if is_x and not (info.get('extractor_key') or 'Twitter').startswith('Twitter'):
            return '외부 링크'
        if info.get('is_live') or info.get('live_status') == 'is_live':
            # yt-dlp에 맡기면 방송이 끝날 때까지 취소도 용량 확인도 되지 않으므로 녹화 기능으로 넘긴다
            live.append(True)
            raise yt_dlp.utils.DownloadCancelled('방송 중')
        if info.get('title'):
            job.title = info['title']
            notify()

    class PartGuard(PostProcessor):
        """멈춘 사이 사이트가 주는 형식이 바뀌었으면(빠른 다시보기 -> mp4, 720p -> 1080p) 처음부터 받는다.
        그대로 이어 붙이면 앞뒤가 다른 깨진 파일이 된다."""

        def run(self, info):
            path = info.get('_filename')
            if path and not info.get('requested_formats'):
                new = f'{info.get("format_id")} {info.get("protocol")} {info.get("filesize")}'
                old = runtime.parts.data.get(path)
                if old and old != new:
                    p = Path(path)
                    for f in p.parent.iterdir():
                        if f.name == p.name + '.ytdl' or f.name.startswith(p.name + '.part'):
                            f.unlink(missing_ok=True)
                if old != new:
                    runtime.parts.put(path, new)
                part_keys.append(path)
            return [], info

    part_keys = []
    # 음원도 이름을 다르게 한다. 같으면 이미 받아 둔 영상을 원본으로 쓰고 지워 버린다.
    suffix = {'best': '', 'mp3': ' MP3', 'm4a': ' M4A'}.get(job.quality, f' {job.quality}p')
    opts = {
        **_format_opts(job.quality),
        'outtmpl': {'default': str(target).replace('%', '%%') + f'/{DATE} %(title).100s [%(id)s]{suffix}.%(ext)s'},
        'windowsfilenames': True, 'noplaylist': True, 'concurrent_fragment_downloads': 4,
        'writethumbnail': runtime.settings['thumbnail'], 'updatetime': False,
        'match_filter': on_match, 'progress_hooks': [on_progress], 'postprocessor_hooks': [on_post],
    }
    paths, error = [], None
    with make_ydl(opts) as ydl:
        ydl.add_post_processor(PartGuard(), when='before_dl')
        try:
            info = ydl.extract_info(url, download=True)
            for e in (info.get('entries') or [info]) if info else []:
                paths += [r['filepath'] for r in (e or {}).get('requested_downloads') or [] if r.get('filepath')]
        except yt_dlp.utils.DownloadCancelled:
            if not live:
                raise low[0] if low else Cancelled() from None
        except yt_dlp.utils.DownloadError as e:
            if job.cancel:
                raise Cancelled from None
            if low:
                raise low[0] from None
            error = e
            if not is_x:  # X는 사진만 있는 글일 수 있으니 아래에서 사진을 찾아본다
                raise
        if is_x and not live and job.quality not in ('mp3', 'm4a'):
            paths += _x_photos(ydl, is_x[1], job, target, notify)
    if live:
        job.live = job.auto_live = True
        return _record_live(job, target, notify)
    for path in part_keys:
        runtime.parts.put(path, None)
    if not paths:
        if error and not re.search('No video could be found|Unsupported URL', str(error)):
            raise error
        raise RuntimeError('받을 수 있는 영상이나 사진이 없습니다.')
    return paths[0]


PHOTO_LIMIT = 100 * 1024 ** 2


def _x_photos(ydl, post_id, job, target, notify):
    """yt-dlp는 X의 동영상만 받으므로 사진은 원본 크기로 따로 저장한다."""
    ie = ydl.get_info_extractor('Twitter')
    try:
        status = ie._extract_status(post_id)
    except Exception as e:
        raise RuntimeError('X 게시물 정보를 읽지 못했습니다: ' + friendly_error(e)) from e
    media = (status.get('extended_entities') or {}).get('media') or []
    photos = list(dict.fromkeys(m['media_url_https'] for m in media
                                if m.get('type') == 'photo' and host_in(m.get('media_url_https') or '', ('twimg.com',))))
    if not photos:
        return []
    text = re.sub(r'https?://t\.co/\w+', '', status.get('full_text') or status.get('text') or '')
    text = ' '.join(text.split())
    day = dt.datetime.fromtimestamp(((int(post_id) >> 22) + 1288834974657) / 1000,
                                    dt.timezone(dt.timedelta(hours=9)))
    if job.title == job.url:
        job.title = text or f'X 사진 {post_id}'
    saved = []
    for n, url in enumerate(photos, 1):
        if job.cancel:
            raise Cancelled
        job.text, job.percent = f'사진 {n}/{len(photos)}', n / len(photos) * 100
        notify()
        base, _, ext = url.partition('?')[0].rpartition('.')
        if ext not in ('jpg', 'jpeg', 'png', 'webp'):
            raise RuntimeError('알 수 없는 사진 형식입니다.')
        path = target / f'{day:%Y-%m-%d} {_safe(text, 60)} [{post_id}]_{n}.{ext}'
        data = ydl.urlopen(f'{base}?format={ext}&name=orig').read(PHOTO_LIMIT + 1)
        if len(data) > PHOTO_LIMIT:
            raise RuntimeError('사진 파일이 비정상적으로 큽니다.')
        tmp = path.with_name(path.name + '.part')
        tmp.write_bytes(data)
        os.replace(tmp, path)
        saved.append(str(path))
    return saved


NOT_LIVE = '아직 시작하지 않았거나 방송 중이 아닙니다.'


def _record_live(job, target, notify):
    """생방송 녹화. 중지하면 그때까지 녹화한 부분을 MP4로 저장한다. 연결이 끊기면 새 파일로 이어서 녹화한다."""
    quality = job.quality if job.quality in ('best', '1080', '720', '480') else 'best'
    sort = _format_opts(quality)['format_sort']

    def fetch():
        with make_ydl({'format': _pick(quality, 'b{0}'), 'format_sort': sort}) as ydl:
            return ydl.extract_info(job.url, download=False)

    info = fetch()
    title = info.get('fulltitle') or info['title']
    job.title = f'[생방송] {title}'
    raws, short, lost_at = [], 0, None
    while True:
        start = time.monotonic()
        raw = _record_part(job, info, target / f'{dt.datetime.now():%Y-%m-%d %H%M} {_safe(title)} [LIVE].ts', notify)
        if raw:
            raws.append(raw)
        if job.cancel or job.low_disk:
            break
        if not raws:
            raise RuntimeError('방송 영상을 받지 못했습니다. 방송이 끝났거나 연령 제한 방송일 수 있습니다.')
        if raw:
            lost_at = time.monotonic()
            short = short + 1 if lost_at - start < 20 else 0
        if short >= 3:
            break  # 조금 받고 끊기기를 되풀이하면 방송이 끝난 것으로 본다
        info = _wait_live(job, fetch, lost_at + RECONNECT, notify)
        if not info:
            break
    if not raws:
        raise Cancelled if job.cancel else DiskLow(runtime.free_space(target) or 0)
    outs = [_to_mp4(job, raw, target, notify) for raw in raws]
    if len(outs) > 1:
        job.note = f'완료 (연결이 끊겨 파일 {len(outs)}개로 저장)'
    return outs[0]


RECONNECT = 180  # 끊긴 방송에 다시 연결해 보는 시간(초)


def _wait_live(job, fetch, until, notify):
    """녹화가 저절로 끝났을 때 방송이 정말 끝났는지 확인한다. 아직 방송 중이면 새 재생 정보를 돌려준다."""
    while time.monotonic() < until:
        job.text = '연결이 끊겨 방송 상태를 확인하는 중'
        notify()
        for _ in range(10):
            if job.cancel:
                return None
            time.sleep(0.5)
        try:
            info = fetch()
            return info if info.get('is_live') and info.get('url') else None
        except Exception as e:
            if friendly_error(e) == NOT_LIVE:
                return None
    job.note = '완료 (연결이 끊긴 곳까지 녹화함)'
    return None


def _record_part(job, info, path, notify):
    """방송을 파일 하나에 녹화한다. 받은 것이 없으면 None."""
    raw = _unique(path)
    headers = ''.join(f'{k}: {v}\r\n' for k, v in (info.get('http_headers') or {}).items())
    proc = subprocess.Popen(
        [str(runtime.tools_dir() / 'ffmpeg.exe'), '-hide_banner', '-loglevel', 'error', '-y',
         '-rw_timeout', '30000000', '-headers', headers, '-i', info['url'], '-c', 'copy', '-f', 'mpegts', str(raw)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    runtime.tie_to_app(proc)
    start, asked = time.monotonic(), None
    while proc.poll() is None:
        free = runtime.free_space(raw.parent)
        if free is not None and free < reserve():
            job.low_disk = True  # 꽉 차서 파일이 깨지기 전에 녹화를 마무리한다
        if (job.cancel or job.low_disk) and asked is None:
            asked = time.monotonic()
            try:
                proc.stdin.write(b'q')
                proc.stdin.flush()
            except OSError:
                pass
        elif asked and time.monotonic() - asked > 15:
            proc.kill()
        size = raw.stat().st_size if raw.exists() else 0
        job.text = '녹화 마무리 중' if asked else f'● 녹화 중 {time_text(time.monotonic() - start)} · {size_text(size)}'
        notify()
        time.sleep(0.5)
    if raw.exists() and raw.stat().st_size:
        return raw
    raw.unlink(missing_ok=True)
    return None


def _to_mp4(job, raw, target, notify):
    """녹화 원본(.ts)을 MP4로 바꾼다. 공간이 없거나 실패하면 원본을 그대로 둔다."""
    free = runtime.free_space(target)
    if free is not None and free < raw.stat().st_size * 1.05:
        return str(raw)
    job.text = 'MP4로 저장 중'
    notify()
    out = _unique(raw.with_suffix('.mp4'))
    proc = subprocess.Popen([str(runtime.tools_dir() / 'ffmpeg.exe'), '-hide_banner', '-loglevel', 'error', '-y',
                             '-i', str(raw), '-c', 'copy', '-movflags', '+faststart', str(out)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=NO_WINDOW)
    runtime.tie_to_app(proc)
    if proc.wait() or not out.exists():
        out.unlink(missing_ok=True)
        return str(raw)
    raw.unlink(missing_ok=True)
    return str(out)
