"""exe에서 가장 먼저 실행된다(downloader.spec의 runtime_hooks).

윈도우는 exe와 같은 폴더의 DLL을 시스템 폴더보다 먼저 찾는다. '다운로드' 폴더에 섞여 든 가짜 DLL이
실행되지 않도록, Qt나 소켓 모듈을 불러오기 전에 진짜 시스템 DLL을 전체 경로로 먼저 올려 둔다.
시작 화면을 띄우는 바깥쪽 프로세스에는 이 코드가 닿지 않아서, 같은 목록을 exe의 매니페스트에도 넣는다.
"""
import ctypes

NAMES = ('cryptbase', 'dnsapi', 'iphlpapi', 'mpr', 'netapi32', 'secur32', 'userenv', 'uxtheme', 'winhttp',
         'winmm', 'd3d11', 'd3d9', 'd3d12', 'dxgi', 'dwmapi', 'profapi', 'version', 'wtsapi32', 'ncrypt',
         'bcrypt', 'sspicli', 'propsys', 'dcomp', 'dwrite', 'd2d1', 'netutils', 'srvcli', 'wkscli',
         'textshaping', 'cryptsp', 'rsaenh', 'msasn1', 'wldp', 'dhcpcsvc', 'dhcpcsvc6', 'rasadhlp',
         'ncryptsslp', 'schannel', 'windowscodecs', 'shcore', 'kernel.appcore', 'dbghelp', 'authz')


def _preload():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)
    for name in NAMES:
        try:
            ctypes.WinDLL(f'{buf.value}\\{name}.dll')
        except OSError:
            pass  # 윈도우 버전에 따라 없는 것도 있다


_preload()
