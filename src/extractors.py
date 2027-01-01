"""yt-dlp에 추가로 등록하는 치지직 추출기.

- 다시보기: yt-dlp 2026.12.12 내장 추출기는 치지직의 새 MPD 형식(mp2t AdaptationSet)에서
  KeyError('sourceURL')로 실패한다. 여기서는 MPD를 직접 읽어 mp4/HLS 주소를 꺼낸다.
- 클립: yt-dlp가 지원하지 않아 새로 만들었다.
"""
import json
import urllib.parse
import xml.etree.ElementTree as ET

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none, parse_iso8601, url_or_none
from yt_dlp.utils.traversal import traverse_obj

API = 'https://api.chzzk.naver.com/service'
NVOD = '{urn:naver:vod:2020}'
MPD = '{urn:mpeg:dash:schema:mpd:2011}'


CHUNK = 8 * 1024 * 1024


class _ChzzkBase(InfoExtractor):
    def _split(self, fmt, video_id, chunk=CHUNK):
        """치지직은 연결마다 속도를 제한한다. mp4 하나를 작은 구간(기본 8MB)으로 나눈 재생목록으로 바꿔서
        yt-dlp가 여러 연결로 받고, 중단해도 구간 단위로 이어받게 한다."""
        try:
            res = self._request_webpage(fmt['url'], video_id, note=False, headers={'Range': 'bytes=0-0'})
            total = int_or_none((res.headers.get('Content-Range') or '').rpartition('/')[2])
            res.close()
        except ExtractorError:
            total = None
        if not total:
            return fmt  # 구간 요청을 지원하지 않으면 그냥 한 번에 받는다
        lines = ['#EXTM3U', '#EXT-X-VERSION:4', '#EXT-X-PLAYLIST-TYPE:VOD']
        for start in range(0, total, chunk):
            lines += ['#EXTINF:1,', f'#EXT-X-BYTERANGE:{min(chunk, total - start)}@{start}', fmt['url']]
        return {**fmt, 'protocol': 'm3u8_native', 'filesize': total,
                'hls_media_playlist_data': '\n'.join([*lines, '#EXT-X-ENDLIST'])}


class DddChzzkVideoIE(_ChzzkBase):
    IE_NAME = 'ddd:chzzk:video'
    _VALID_URL = r'https?://(?:m\.)?chzzk\.naver\.com/video/(?P<id>\d+)'

    def _mpd_formats(self, text):
        formats, seen = [], set()
        for rep in ET.fromstring(text).iter(f'{MPD}Representation'):
            common = {
                'width': int_or_none(rep.get('width')),
                'height': int_or_none(rep.get('height')),
                'tbr': int_or_none(rep.get('bandwidth'), 1000),
                'vcodec': 'none',
                'acodec': 'none',
                'ext': 'mp4',
            }
            for codec in (rep.get('codecs') or '').split(','):
                key = 'acodec' if codec.startswith(('mp4a', 'opus', 'ac-3')) else 'vcodec'
                if codec:
                    common[key] = codec.strip()
            labels = {x.get('kind'): x.text for x in rep.iter(f'{NVOD}Label')}
            common['fps'] = int_or_none(labels.get('fps')) or int_or_none(rep.get('frameRate'))

            base = url_or_none((rep.findtext(f'{MPD}BaseURL') or '').strip())
            m3u = url_or_none(rep.get(f'{NVOD}m3u'))
            if base and '.mp4' in base and base not in seen:
                seen.add(base)
                formats.append({**common, 'url': base, 'format_id': f'mp4-{common["height"]}',
                                'protocol': 'https', 'source_preference': 1})
            elif m3u and m3u not in seen:
                seen.add(m3u)
                formats.append({**common, 'url': m3u, 'format_id': f'hls-{common["height"]}',
                                'protocol': 'm3u8_native',
                                # 조각 주소에도 서명을 붙여야 400 오류가 나지 않는다
                                'extra_param_to_segment_url': urllib.parse.urlparse(m3u).query})
        return formats

    def _real_extract(self, url):
        video_id = self._match_id(url)
        meta = self._download_json(f'{API}/v3/videos/{video_id}', video_id)['content']
        if not meta:
            raise ExtractorError('삭제되었거나 비공개인 치지직 영상입니다.', expected=True)

        formats = []
        if meta.get('vodStatus') == 'ABR_HLS':
            if not meta.get('inKey'):
                raise ExtractorError('성인 인증 또는 구독이 필요한 치지직 영상입니다. 설정에서 쿠키 파일을 등록해 주세요.', expected=True)
            formats = self._mpd_formats(self._download_webpage(
                f'https://apis.naver.com/neonplayer/vodplay/v2/playback/{meta["videoId"]}', video_id,
                note='Downloading playback info', query={'key': meta['inKey']},
                headers={'Accept': 'application/dash+xml'}))
            mp4s = [f for f in formats if f['protocol'] == 'https']
            formats = [self._split(f, video_id) for f in mp4s] or formats
        elif meta.get('liveRewindPlaybackJson'):
            playback = self._parse_json(meta['liveRewindPlaybackJson'], video_id)
            path = traverse_obj(playback, ('media', ..., 'path', {url_or_none}), get_all=False)
            if path:
                formats = self._extract_m3u8_formats(path, video_id, 'mp4', m3u8_id='hls')
        if not formats:
            raise ExtractorError('치지직이 아직 영상을 처리 중이거나 재생 정보를 주지 않습니다.', expected=True)

        return {
            'id': video_id,
            'title': meta.get('videoTitle') or video_id,
            'formats': formats,
            'thumbnail': url_or_none(meta.get('thumbnailImageUrl')),
            'timestamp': int_or_none(meta.get('publishDateAt'), 1000),
            'duration': int_or_none(meta.get('duration')),
            'channel': traverse_obj(meta, ('channel', 'channelName')),
            'channel_id': traverse_obj(meta, ('channel', 'channelId')),
        }


class DddChzzkClipIE(_ChzzkBase):
    IE_NAME = 'ddd:chzzk:clip'
    _VALID_URL = r'https?://(?:m\.)?chzzk\.naver\.com/(?:embed/)?clips?/(?P<id>[\w-]+)'

    def _real_extract(self, url):
        clip_id = self._match_id(url)
        info = self._download_json(f'{API}/v1/play-info/clip/{clip_id}', clip_id)['content'] or {}
        if not info.get('inKey'):
            raise ExtractorError('삭제되었거나 성인 인증이 필요한 클립입니다.', expected=True)
        detail = traverse_obj(self._download_json(
            f'{API}/v1/clips/{clip_id}/detail', clip_id, fatal=False), ('content', {dict})) or {}
        play = json.loads(self._download_webpage(
            f'https://apis.naver.com/rmcnmv/rmcnmv/vod/play/v2.0/{info["videoId"]}', clip_id,
            note='Downloading clip playback info', query={'key': info['inKey']}))

        formats = []
        for v in traverse_obj(play, ('videos', 'list', lambda _, v: url_or_none(v['source']))):
            height = int_or_none(traverse_obj(v, ('encodingOption', 'height')))
            formats.append({
                'url': v['source'], 'ext': 'mp4', 'format_id': f'mp4-{height}', 'height': height,
                'width': int_or_none(traverse_obj(v, ('encodingOption', 'width'))),
                'tbr': traverse_obj(v, ('bitrate', 'video')),
                'filesize': int_or_none(v.get('size')),
            })
        # mp4가 없는 클립은 HLS로 받는다
        if not formats:
            for s in traverse_obj(play, ('streams', lambda _, v: url_or_none(v['source']))):
                query = {k['name']: k['value'] for k in s.get('keys') or [] if k.get('type') == 'param'}
                src = s['source'] + ('&' if '?' in s['source'] else '?') + urllib.parse.urlencode(query)
                formats.extend(self._extract_m3u8_formats(src, clip_id, 'mp4', m3u8_id='hls', query=query, fatal=False))
        if not formats:
            raise ExtractorError('클립 재생 주소를 찾지 못했습니다.', expected=True)
        formats = [self._split(f, clip_id, 1024 * 1024) if f['format_id'].startswith('mp4') else f for f in formats]

        return {
            'id': clip_id,
            'title': detail.get('clipTitle') or info.get('contentTitle') or clip_id,
            'formats': formats,
            'thumbnail': url_or_none(detail.get('thumbnailImageUrl')),
            # createdDate는 한국 시간
            'timestamp': (parse_iso8601(detail.get('createdDate'), delimiter=' ') or 32400) - 32400 or None,
            'duration': int_or_none(detail.get('duration')),
            'channel': traverse_obj(info, ('ownerChannel', 'channelName')),
            'channel_id': traverse_obj(info, ('ownerChannel', 'channelId')),
        }
