import ctypes
import json
import threading
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, quote, urlparse

from PyQt5 import sip
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QWidget

from config import ASSETS_DIR, BIN_DIR, DEFAULT_CACHE_DIR

_HLS_JS_BYTES: Optional[bytes] = None
_HTTP_PORT: Optional[int] = None
_HTTP_LOCK = threading.Lock()
_WV2_DLL = None

_PLAYER_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; user-select: none; -webkit-user-select: none; }
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #090C12; overflow: hidden;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
  }
  .wrap {
    display: flex; flex-direction: column; width: 100%; height: 100%;
    background: #090C12; border-radius: 12px; overflow: hidden;
  }
  .stage {
    position: relative; flex: 1; min-height: 0;
    background: #05070B; cursor: pointer;
    display: flex; align-items: center; justify-content: center;
  }
  video {
    width: 100%; height: 100%; object-fit: contain; display: block;
    background: #05070B;
  }
  /* 封面预加载层 */
  .poster-layer {
    position: absolute; inset: 0; z-index: 30;
    background: #07090E; display: flex; align-items: center; justify-content: center;
  }
  .poster-layer.hidden { display: none; }
  .poster-layer img {
    position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover;
  }
  .loading-card {
    position: relative; z-index: 2;
    background: rgba(12, 16, 26, 0.85);
    border: 1px solid rgba(102, 192, 244, 0.55);
    border-radius: 16px; padding: 16px 24px;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
    color: #F1F5F9; font-size: 13px; font-weight: 600;
  }
  .spinner {
    width: 32px; height: 32px; border-radius: 50%;
    border: 3.5px solid rgba(255, 255, 255, 0.18);
    border-top-color: #60A5FA;
    animation: spin 0.75s linear infinite;
  }
  .spinner.sm { width: 20px; height: 20px; border-width: 2.5px; }
  @keyframes spin { to { transform: rotate(360deg); } }

  /* 播放中缓冲提示 */
  .buf-pill {
    position: absolute; z-index: 25;
    background: rgba(12, 16, 26, 0.82);
    border: 1px solid rgba(102, 192, 244, 0.5);
    border-radius: 14px; padding: 10px 18px;
    display: none; align-items: center; gap: 10px;
    color: #F1F5F9; font-size: 12px; font-weight: 600;
    pointer-events: none;
  }
  .buf-pill.show { display: flex; }

  /* 暂停中央大按钮 */
  .center-play {
    position: absolute; z-index: 20;
    width: 68px; height: 68px; border-radius: 50%;
    background: rgba(15, 20, 32, 0.78);
    border: 2px solid rgba(102, 192, 244, 0.85);
    display: none; align-items: center; justify-content: center;
    cursor: pointer; transition: transform 0.12s ease, background 0.15s ease;
  }
  .center-play.show { display: flex; }
  .center-play:hover { background: rgba(59, 130, 246, 0.9); border-color: #FFFFFF; transform: scale(1.05); }
  .center-play svg { width: 28px; height: 28px; fill: #FFFFFF; margin-left: 3px; }

  /* Steam 经典底部控制栏 */
  .ctrl-bar {
    height: 42px; flex-shrink: 0;
    background: #121824; border-top: 1px solid #1E293B;
    display: flex; align-items: center; gap: 10px; padding: 0 14px 0 12px;
  }
  .icon-btn {
    width: 28px; height: 28px; border-radius: 6px;
    background: rgba(102, 192, 244, 0.15); border: 1px solid #3B82F6;
    display: flex; align-items: center; justify-content: center;
    cursor: pointer; padding: 0; flex-shrink: 0;
  }
  .icon-btn:hover { background: rgba(102, 192, 244, 0.28); }
  .icon-btn.plain { background: transparent; border-color: transparent; width: 26px; height: 26px; }
  .icon-btn.plain:hover { background: rgba(255, 255, 255, 0.1); }
  .icon-btn svg { width: 14px; height: 14px; fill: #E2E8F0; }

  .seek-wrap {
    position: relative; flex: 1; height: 22px;
    display: flex; align-items: center; cursor: pointer;
  }
  .seek-track {
    position: relative; width: 100%; height: 4px;
    background: #263248; border-radius: 2px; overflow: visible;
  }
  .seek-buf {
    position: absolute; top: 0; height: 4px;
    background: rgba(255, 255, 255, 0.65); border-radius: 2px;
    pointer-events: none;
  }
  .seek-play {
    position: absolute; top: 0; left: 0; height: 4px; width: 0%;
    background: #66C0F4; border-radius: 2px; pointer-events: none;
  }
  .seek-thumb {
    position: absolute; top: 50%; left: 0%;
    width: 11px; height: 11px; border-radius: 50%;
    background: #66C0F4; transform: translate(-50%, -50%);
    pointer-events: none; transition: width 0.1s, height 0.1s, background 0.1s;
  }
  .seek-wrap:hover .seek-thumb { width: 13px; height: 13px; background: #FFFFFF; }

  .time-txt {
    color: #94A3B8; font-size: 11px; font-weight: 600;
    min-width: 78px; text-align: center; flex-shrink: 0;
  }
  .vol-wrap {
    position: relative; width: 70px; height: 22px;
    display: flex; align-items: center; cursor: pointer; flex-shrink: 0;
  }
  .vol-track { position: relative; width: 100%; height: 4px; background: #263248; border-radius: 2px; }
  .vol-fill { position: absolute; top: 0; left: 0; height: 4px; width: 80%; background: #66C0F4; border-radius: 2px; }
  .vol-thumb {
    position: absolute; top: 50%; left: 80%; width: 10px; height: 10px;
    border-radius: 50%; background: #E2E8F0; transform: translate(-50%, -50%);
  }
</style>
</head>
<body>
<div class="wrap">
  <div class="stage" id="stage">
    <video id="vid" playsinline></video>
    <div class="center-play" id="centerPlay">
      <svg viewBox="0 0 24 24"><polygon points="6,4 20,12 6,20"/></svg>
    </div>
    <div class="buf-pill" id="bufPill">
      <div class="spinner sm"></div><span>正在缓冲...</span>
    </div>
    <div class="poster-layer" id="posterLayer">
      <img id="posterImg" alt="" />
      <div class="loading-card">
        <div class="spinner"></div>
        <span id="posterHint">正在缓冲视频...</span>
      </div>
    </div>
  </div>
  <div class="ctrl-bar">
    <button class="icon-btn" id="playBtn" title="播放/暂停 (Space)"></button>
    <div class="seek-wrap" id="seekWrap">
      <div class="seek-track" id="seekTrack">
        <div id="bufContainer"></div>
        <div class="seek-play" id="seekPlay"></div>
        <div class="seek-thumb" id="seekThumb"></div>
      </div>
    </div>
    <div class="time-txt" id="timeTxt">00:00 / 00:00</div>
    <button class="icon-btn plain" id="volBtn" title="静音"></button>
    <div class="vol-wrap" id="volWrap">
      <div class="vol-track" id="volTrack">
        <div class="vol-fill" id="volFill"></div>
        <div class="vol-thumb" id="volThumb"></div>
      </div>
    </div>
  </div>
</div>
<script src="/hls.min.js"></script>
<script>
(function() {
  const qs = new URLSearchParams(location.search);
  const src = qs.get('src') || '';
  const thumb = qs.get('thumb') || '';
  const initVol = Math.max(0, Math.min(1, parseFloat(qs.get('vol') || '0.8')));

  const vid = document.getElementById('vid');
  const stage = document.getElementById('stage');
  const posterLayer = document.getElementById('posterLayer');
  const posterImg = document.getElementById('posterImg');
  const posterHint = document.getElementById('posterHint');
  const centerPlay = document.getElementById('centerPlay');
  const bufPill = document.getElementById('bufPill');
  const playBtn = document.getElementById('playBtn');
  const seekWrap = document.getElementById('seekWrap');
  const seekPlay = document.getElementById('seekPlay');
  const seekThumb = document.getElementById('seekThumb');
  const bufContainer = document.getElementById('bufContainer');
  const timeTxt = document.getElementById('timeTxt');
  const volBtn = document.getElementById('volBtn');
  const volWrap = document.getElementById('volWrap');
  const volFill = document.getElementById('volFill');
  const volThumb = document.getElementById('volThumb');

  const ICON_PLAY = '<svg viewBox="0 0 24 24"><polygon points="6,4 20,12 6,20"/></svg>';
  const ICON_PAUSE = '<svg viewBox="0 0 24 24"><rect x="5" y="4" width="4.5" height="16" rx="1"/><rect x="14.5" y="4" width="4.5" height="16" rx="1"/></svg>';
  const ICON_VOL = '<svg viewBox="0 0 24 24"><polygon points="3,9 7,9 12,4 12,20 7,15 3,15"/><path d="M15.5 8.5a5 5 0 0 1 0 7" stroke="#E2E8F0" stroke-width="2" fill="none" stroke-linecap="round"/></svg>';
  const ICON_MUTE = '<svg viewBox="0 0 24 24"><polygon points="3,9 7,9 12,4 12,20 7,15 3,15"/><line x1="15" y1="9" x2="21" y2="15" stroke="#E2E8F0" stroke-width="2" stroke-linecap="round"/><line x1="21" y1="9" x2="15" y2="15" stroke="#E2E8F0" stroke-width="2" stroke-linecap="round"/></svg>';

  if (thumb) posterImg.src = thumb; else posterImg.style.display = 'none';
  vid.volume = initVol;
  let lastVol = initVol > 0 ? initVol : 0.8;
  let started = false;
  let seekingDrag = false;
  let bufTimer = null;

  const post = (obj) => {
    try { window.chrome && window.chrome.webview && window.chrome.webview.postMessage(JSON.stringify(obj)); } catch (e) {}
  };
  const fmt = (sec) => {
    const s = Math.max(0, Math.floor(sec || 0));
    return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  };
  const syncPlayUI = () => {
    const paused = vid.paused || vid.ended;
    playBtn.innerHTML = paused ? ICON_PLAY : ICON_PAUSE;
    if (started) centerPlay.classList.toggle('show', paused);
  };
  const syncVolUI = () => {
    const v = vid.muted ? 0 : vid.volume;
    volBtn.innerHTML = v === 0 ? ICON_MUTE : ICON_VOL;
    volFill.style.width = (v * 100) + '%';
    volThumb.style.left = (v * 100) + '%';
  };
  const renderBuffered = () => {
    const dur = vid.duration;
    if (!dur || !isFinite(dur)) return;
    let html = '';
    for (let i = 0; i < vid.buffered.length; i++) {
      const s = Math.max(0, vid.buffered.start(i) / dur);
      const e = Math.min(1, vid.buffered.end(i) / dur);
      if (e > s) {
        html += `<div class="seek-buf" style="left:${s*100}%;width:${(e-s)*100}%;"></div>`;
      }
    }
    bufContainer.innerHTML = html;
  };
  const updateTimeUI = () => {
    const dur = vid.duration || 0;
    const cur = vid.currentTime || 0;
    if (!seekingDrag && dur > 0) {
      const pct = Math.max(0, Math.min(100, (cur / dur) * 100));
      seekPlay.style.width = pct + '%';
      seekThumb.style.left = pct + '%';
    }
    timeTxt.textContent = fmt(cur) + ' / ' + fmt(dur);
    renderBuffered();
  };

  const togglePlay = () => {
    if (vid.ended) { vid.currentTime = 0; vid.play(); return; }
    if (vid.paused) vid.play(); else vid.pause();
  };

  stage.addEventListener('click', (e) => {
    if (e.target === stage || e.target === vid || e.target === centerPlay || centerPlay.contains(e.target)) {
      togglePlay();
    }
  });
  playBtn.addEventListener('click', (e) => { e.stopPropagation(); togglePlay(); });

  // 滚轮切换媒体
  stage.addEventListener('wheel', (e) => {
    if (e.deltaY !== 0) {
      e.preventDefault();
      post({type: 'wheel', dy: e.deltaY > 0 ? -120 : 120});
    }
  }, {passive: false});

  // 进度条点击与拖拽
  const seekAtClientX = (clientX, commit) => {
    const rect = seekWrap.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    seekPlay.style.width = (ratio * 100) + '%';
    seekThumb.style.left = (ratio * 100) + '%';
    if (commit && vid.duration > 0) {
      const target = Math.min(ratio * vid.duration, Math.max(0, vid.duration - 0.25));
      const wasEnded = vid.ended;
      vid.currentTime = target;
      if (wasEnded) vid.play();
    }
  };
  seekWrap.addEventListener('mousedown', (e) => { seekingDrag = true; seekAtClientX(e.clientX, false); });
  window.addEventListener('mousemove', (e) => { if (seekingDrag) seekAtClientX(e.clientX, false); });
  window.addEventListener('mouseup', (e) => {
    if (seekingDrag) { seekingDrag = false; seekAtClientX(e.clientX, true); }
  });

  // 音量控制
  let volDrag = false;
  const setVolAtX = (clientX) => {
    const rect = volWrap.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    vid.volume = ratio;
    vid.muted = (ratio === 0);
    if (ratio > 0.05) lastVol = ratio;
    syncVolUI();
    post({type: 'vol', val: Math.round(ratio * 100)});
  };
  volWrap.addEventListener('mousedown', (e) => { volDrag = true; setVolAtX(e.clientX); });
  window.addEventListener('mousemove', (e) => { if (volDrag) setVolAtX(e.clientX); });
  window.addEventListener('mouseup', () => { volDrag = false; });
  volBtn.addEventListener('click', () => {
    if (vid.muted || vid.volume === 0) { vid.muted = false; vid.volume = lastVol; }
    else { lastVol = Math.max(0.1, vid.volume); vid.muted = true; }
    syncVolUI();
    post({type: 'vol', val: vid.muted ? 0 : Math.round(vid.volume * 100)});
  });

  // 视频状态事件
  vid.addEventListener('playing', () => {
    started = true;
    posterLayer.classList.add('hidden');
    clearTimeout(bufTimer);
    bufPill.classList.remove('show');
    syncPlayUI();
  });
  vid.addEventListener('pause', syncPlayUI);
  vid.addEventListener('ended', syncPlayUI);
  vid.addEventListener('timeupdate', updateTimeUI);
  vid.addEventListener('progress', renderBuffered);
  vid.addEventListener('waiting', () => {
    if (!started) return;
    clearTimeout(bufTimer);
    bufTimer = setTimeout(() => bufPill.classList.add('show'), 220);
  });
  vid.addEventListener('seeked', () => {
    clearTimeout(bufTimer);
    bufPill.classList.remove('show');
    updateTimeUI();
  });

  window.__togglePlay = togglePlay;
  window.__pauseVideo = () => { if (!vid.paused) vid.pause(); };
  window.__resumeVideo = () => { if (vid.ended) vid.currentTime = 0; vid.play().catch(() => {}); };
  window.__setVol = (v) => { vid.volume = Math.max(0, Math.min(1, v / 100)); vid.muted = (v === 0); syncVolUI(); };

  syncPlayUI();
  syncVolUI();

  // 启动加载 HLS 或直链 MP4
  if (src.includes('.m3u8') && window.Hls && Hls.isSupported()) {
    const hls = new Hls({
      backBufferLength: 120,
      maxBufferLength: 30,
      maxMaxBufferLength: 120,
      enableWorker: true
    });
    hls.loadSource(src);
    hls.attachMedia(vid);
    hls.on(Hls.Events.MANIFEST_PARSED, () => { vid.play().catch(() => {}); });
    hls.on(Hls.Events.ERROR, (ev, data) => {
      if (data.fatal && !started) posterHint.textContent = '视频缓冲失败，可滚轮切换下一个';
    });
  } else {
    vid.src = src;
    vid.play().catch(() => {});
  }
})();
</script>
</body>
</html>
"""


def _ensure_http_server() -> int:
    global _HLS_JS_BYTES, _HTTP_PORT
    with _HTTP_LOCK:
        if _HTTP_PORT is not None:
            return _HTTP_PORT
        hls_path = ASSETS_DIR / "hls.min.js"
        _HLS_JS_BYTES = hls_path.read_bytes() if hls_path.is_file() else b""
        html_bytes = _PLAYER_HTML.encode("utf-8")

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                path = urlparse(self.path).path
                if path == "/hls.min.js":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/javascript; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(_HLS_JS_BYTES or b"")
                elif path == "/player.html":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_bytes)
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        _HTTP_PORT = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return _HTTP_PORT


def _get_wv2_loader():
    global _WV2_DLL
    if _WV2_DLL is None:
        dll_path = BIN_DIR / "WebView2Loader.dll"
        _WV2_DLL = ctypes.WinDLL(str(dll_path))
        fn = _WV2_DLL.CreateCoreWebView2EnvironmentWithOptions
        fn.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = ctypes.HRESULT
    return _WV2_DLL


class _ComCallback:
    def __init__(self, fn, a1_type=ctypes.HRESULT) -> None:
        self._fn = fn
        qi_t = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        ar_t = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        inv_t = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, a1_type, ctypes.c_void_p)

        def _qi(this, riid, ppv):
            if ppv:
                ppv[0] = this
            return 0

        self._qi = qi_t(_qi)
        self._ar = ar_t(lambda this: 1)
        self._rl = ar_t(lambda this: 1)
        self._inv = inv_t(self._on_invoke)

        class Vtbl(ctypes.Structure):
            _fields_ = [("QueryInterface", qi_t), ("AddRef", ar_t), ("Release", ar_t), ("Invoke", inv_t)]

        class Obj(ctypes.Structure):
            _fields_ = [("lpVtbl", ctypes.POINTER(Vtbl))]

        self._vtbl = Vtbl(self._qi, self._ar, self._rl, self._inv)
        self._obj = Obj(ctypes.pointer(self._vtbl))
        self.ptr = ctypes.byref(self._obj)

    def _on_invoke(self, this, a1, a2) -> int:
        self._fn(a1, a2)
        return 0


def _vcall(ptr: int, idx: int, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])


class WebViewVideoWidget(QWidget):
    """基于 Windows Edge WebView2 + hls.js 的超轻量 Steam 经典播放器控件。"""

    wheel_scrolled = pyqtSignal(int)
    volume_changed = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setMinimumSize(760, 440)
        self.setStyleSheet("background-color: #090C12; border-radius: 12px;")
        self._env_ptr: Optional[int] = None
        self._ctrl_ptr: Optional[int] = None
        self._wv_ptr: Optional[int] = None
        self._pending_nav: Optional[str] = None
        self._cbs = []
        self._closed = False
        self._init_webview()

    def _init_webview(self) -> None:
        loader = _get_wv2_loader()
        udir = DEFAULT_CACHE_DIR / "wv2_profile"
        udir.mkdir(parents=True, exist_ok=True)
        cb = _ComCallback(self._on_env_created, ctypes.HRESULT)
        self._cbs.append(cb)
        loader.CreateCoreWebView2EnvironmentWithOptions(None, str(udir), None, cb.ptr)

    def _on_env_created(self, hr: int, env_ptr: int) -> None:
        if self._closed or sip.isdeleted(self) or hr != 0 or not env_ptr:
            return
        self._env_ptr = env_ptr
        cb = _ComCallback(self._on_ctrl_created, ctypes.HRESULT)
        self._cbs.append(cb)
        _vcall(env_ptr, 3, ctypes.HRESULT, wintypes.HWND, ctypes.c_void_p)(env_ptr, int(self.winId()), cb.ptr)

    def _on_ctrl_created(self, hr: int, ctrl_ptr: int) -> None:
        if self._closed or sip.isdeleted(self) or hr != 0 or not ctrl_ptr:
            return
        self._ctrl_ptr = ctrl_ptr
        _vcall(ctrl_ptr, 1, ctypes.c_ulong)(ctrl_ptr)
        self._sync_bounds()
        _vcall(ctrl_ptr, 4, ctypes.HRESULT, wintypes.BOOL)(ctrl_ptr, self.isVisible())

        wv = ctypes.c_void_p()
        _vcall(ctrl_ptr, 25, ctypes.HRESULT, ctypes.POINTER(ctypes.c_void_p))(ctrl_ptr, ctypes.byref(wv))
        self._wv_ptr = wv.value

        cb_msg = _ComCallback(self._on_web_message, ctypes.c_void_p)
        self._cbs.append(cb_msg)
        tok = ctypes.c_int64()
        _vcall(self._wv_ptr, 34, ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64))(
            self._wv_ptr, cb_msg.ptr, ctypes.byref(tok)
        )
        if self._pending_nav:
            url = self._pending_nav
            self._pending_nav = None
            _vcall(self._wv_ptr, 5, ctypes.HRESULT, wintypes.LPCWSTR)(self._wv_ptr, url)

    def _on_web_message(self, _sender, args) -> None:
        if self._closed or sip.isdeleted(self) or not args:
            return
        s_ptr = wintypes.LPWSTR()
        hr = _vcall(args, 5, ctypes.HRESULT, ctypes.POINTER(wintypes.LPWSTR))(args, ctypes.byref(s_ptr))
        if hr == 0 and s_ptr.value:
            try:
                data = json.loads(s_ptr.value)
                t = data.get("type")
                if t == "wheel":
                    self.wheel_scrolled.emit(int(data.get("dy", 0)))
                elif t == "vol":
                    self.volume_changed.emit(int(data.get("val", 80)))
            except Exception:
                pass
            finally:
                ctypes.windll.ole32.CoTaskMemFree(s_ptr)

    def _sync_bounds(self) -> None:
        if not self._ctrl_ptr or self._closed or sip.isdeleted(self):
            return
        dpr = self.devicePixelRatioF()
        w = max(1, int(self.width() * dpr))
        h = max(1, int(self.height() * dpr))
        _vcall(self._ctrl_ptr, 6, ctypes.HRESULT, wintypes.RECT)(self._ctrl_ptr, wintypes.RECT(0, 0, w, h))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_bounds()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._ctrl_ptr and not self._closed:
            _vcall(self._ctrl_ptr, 4, ctypes.HRESULT, wintypes.BOOL)(self._ctrl_ptr, True)
            self._sync_bounds()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._ctrl_ptr and not self._closed:
            _vcall(self._ctrl_ptr, 4, ctypes.HRESULT, wintypes.BOOL)(self._ctrl_ptr, False)

    def load_video(self, url: str, thumb: str = "", volume: int = 80) -> None:
        port = _ensure_http_server()
        vol_f = max(0.0, min(1.0, volume / 100.0))
        nav_url = f"http://127.0.0.1:{port}/player.html?src={quote(url, safe='')}&thumb={quote(thumb, safe='')}&vol={vol_f:.2f}"
        if self._wv_ptr and not self._closed:
            _vcall(self._wv_ptr, 5, ctypes.HRESULT, wintypes.LPCWSTR)(self._wv_ptr, nav_url)
        else:
            self._pending_nav = nav_url

    def exec_js(self, script: str) -> None:
        if self._wv_ptr and not self._closed:
            _vcall(self._wv_ptr, 29, ctypes.HRESULT, wintypes.LPCWSTR, ctypes.c_void_p)(self._wv_ptr, script, None)

    def pause_video(self) -> None:
        self.exec_js("window.__pauseVideo && window.__pauseVideo()")

    def resume_video(self) -> None:
        self.exec_js("window.__resumeVideo && window.__resumeVideo()")

    def toggle_play(self) -> None:
        self.exec_js("window.__togglePlay && window.__togglePlay()")

    def set_volume(self, vol: int) -> None:
        self.exec_js(f"window.__setVol && window.__setVol({int(vol)})")

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._ctrl_ptr:
            try:
                _vcall(self._ctrl_ptr, 24, ctypes.HRESULT)(self._ctrl_ptr)
                _vcall(self._ctrl_ptr, 2, ctypes.c_ulong)(self._ctrl_ptr)
            except Exception:
                pass
            self._ctrl_ptr = None
        self._wv_ptr = None
        self._env_ptr = None
        self._cbs.clear()
