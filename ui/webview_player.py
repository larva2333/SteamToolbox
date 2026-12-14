from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
import ctypes
import json
import os
import re
import shutil
import threading
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from PyQt5 import sip
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QWidget

from config import ASSETS_DIR, BIN_DIR, DEFAULT_CACHE_DIR

_HLS_JS_BYTES: Optional[bytes] = None
_HTTP_PORT: Optional[int] = None
_HTTP_LOCK = threading.Lock()
_WV2_DLL = None

# 本地并发预取代理缓存（最多保留 48MB 分片，突破单路 CDN 限速）
_HLS_POOL = ThreadingHTTPServer if False else ThreadPoolExecutor(max_workers=8)
_HLS_CACHE_LOCK = threading.Lock()
_HLS_MEM_CACHE: "OrderedDict[str, Tuple[bytes, str]]" = OrderedDict()
_HLS_MEM_BYTES = 0
_HLS_MEM_LIMIT = 48 * 1024 * 1024
_HLS_INFLIGHT: Dict[str, Future] = {}
_HLS_NEXT_SEGS: Dict[str, List[str]] = {}
_PROXY_TLS = threading.local()

_IPC_LOCK = threading.Lock()
_IPC_CMDS: List[Dict] = []
_IPC_EVENTS: List[Dict] = []


def push_player_cmd(cmd: Dict) -> None:
    with _IPC_LOCK:
        _IPC_CMDS.append(cmd)


def pop_player_events() -> List[Dict]:
    with _IPC_LOCK:
        ev = list(_IPC_EVENTS)
        _IPC_EVENTS.clear()
        return ev


def clear_player_ipc() -> None:
    with _IPC_LOCK:
        _IPC_CMDS.clear()
        _IPC_EVENTS.clear()

# 全局复用单个 WebView2 Environment，避免多实例并发争抢 userDataFolder 锁造成死机
_SHARED_ENV_PTR: Optional[int] = None
_ENV_CREATING = False
_ENV_WAITERS: List[Callable[[int, Optional[int]], None]] = []
_ENV_KEEPALIVE_CBS = []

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
  .video-slot {
    position: absolute; inset: 0; width: 100%; height: 100%;
    object-fit: contain; display: none; background: #05070B;
  }
  .video-slot.active { display: block; }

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

  /* 画质选择器 */
  .qual-wrap { position: relative; flex-shrink: 0; }
  .qual-btn {
    height: 24px; padding: 0 9px; border-radius: 6px;
    background: rgba(255, 255, 255, 0.08); border: 1px solid rgba(255, 255, 255, 0.16);
    color: #E2E8F0; font-size: 11px; font-weight: 600; cursor: pointer;
    display: flex; align-items: center; gap: 4px;
  }
  .qual-btn:hover { border-color: #3B82F6; background: rgba(59, 130, 246, 0.22); }
  .qual-btn.hidden { display: none; }
  .qual-menu {
    position: absolute; right: 0; bottom: 32px; z-index: 60;
    min-width: 96px; padding: 5px;
    background: #151B27; border: 1px solid #3B82F6; border-radius: 10px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.65);
    display: none; flex-direction: column; gap: 2px;
  }
  .qual-menu.open { display: flex; }
  .qual-opt {
    padding: 6px 10px; border-radius: 6px; border: none; background: transparent;
    color: #CBD5E1; font-size: 11px; font-weight: 600; text-align: left; cursor: pointer;
  }
  .qual-opt:hover { background: rgba(59, 130, 246, 0.22); color: #FFFFFF; }
  .qual-opt.active { background: rgba(102, 192, 244, 0.25); color: #66C0F4; }
</style>
</head>
<body>
<div class="wrap">
  <div class="stage" id="stage">
    <div class="center-play" id="centerPlay">
      <svg viewBox="0 0 24 24"><polygon points="6,4 20,12 6,20"/></svg>
    </div>
    <div class="buf-pill" id="bufPill">
      <div class="spinner sm"></div><span>正在缓冲...</span>
    </div>
    <div class="poster-layer hidden" id="posterLayer">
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
      <div class="seek-track">
        <div id="bufContainer"></div>
        <div class="seek-play" id="seekPlay"></div>
        <div class="seek-thumb" id="seekThumb"></div>
      </div>
    </div>
    <div class="time-txt" id="timeTxt">00:00 / 00:00</div>
    <div class="qual-wrap" id="qualWrap">
      <button class="qual-btn hidden" id="qualBtn" title="切换视频画质">自动</button>
      <div class="qual-menu" id="qualMenu"></div>
    </div>
    <button class="icon-btn plain" id="volBtn" title="静音"></button>
    <div class="vol-wrap" id="volWrap">
      <div class="vol-track">
        <div class="vol-fill" id="volFill"></div>
        <div class="vol-thumb" id="volThumb"></div>
      </div>
    </div>
  </div>
</div>
<script src="/hls.min.js"></script>
<script>
(function() {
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
  const qualBtn = document.getElementById('qualBtn');
  const qualMenu = document.getElementById('qualMenu');

  const ICON_PLAY = '<svg viewBox="0 0 24 24"><polygon points="6,4 20,12 6,20"/></svg>';
  const ICON_PAUSE = '<svg viewBox="0 0 24 24"><rect x="5" y="4" width="4.5" height="16" rx="1"/><rect x="14.5" y="4" width="4.5" height="16" rx="1"/></svg>';
  const ICON_VOL = '<svg viewBox="0 0 24 24"><polygon points="3,9 7,9 12,4 12,20 7,15 3,15"/><path d="M15.5 8.5a5 5 0 0 1 0 7" stroke="#E2E8F0" stroke-width="2" fill="none" stroke-linecap="round"/></svg>';
  const ICON_MUTE = '<svg viewBox="0 0 24 24"><polygon points="3,9 7,9 12,4 12,20 7,15 3,15"/><line x1="15" y1="9" x2="21" y2="15" stroke="#E2E8F0" stroke-width="2" stroke-linecap="round"/><line x1="21" y1="9" x2="15" y2="15" stroke="#E2E8F0" stroke-width="2" stroke-linecap="round"/></svg>';

  const slots = {}; // idx -> { vid, hls, started }
  let activeIdx = null;
  let globalVol = 0.8;
  let lastVol = 0.8;
  let globalMuted = false;
  let seekingDrag = false;
  let bufTimer = null;
  let preferredQualHeight = 0; // 0 表示默认“自动”

  const syncQualityUI = () => {
    const sl = curSlot();
    if (!sl || !sl.hls || !sl.levels || sl.levels.length <= 1) {
      qualBtn.classList.add('hidden');
      qualMenu.classList.remove('open');
      return;
    }
    qualBtn.classList.remove('hidden');
    const isAuto = sl.selectedLevel === -1;
    if (isAuto) {
      const curLv = sl.hls.currentLevel >= 0 ? sl.levels[sl.hls.currentLevel] : null;
      qualBtn.textContent = (curLv && curLv.height) ? `自动 (${curLv.height}p)` : '自动';
    } else {
      const selLv = sl.levels[sl.selectedLevel];
      qualBtn.textContent = (selLv && selLv.height) ? `${selLv.height}p` : '高清';
    }

    qualMenu.innerHTML = '';
    const mkOpt = (label, lvIdx) => {
      const b = document.createElement('button');
      b.className = 'qual-opt' + (sl.selectedLevel === lvIdx ? ' active' : '');
      b.textContent = label;
      b.onclick = (e) => {
        e.stopPropagation();
        qualMenu.classList.remove('open');
        sl.selectedLevel = lvIdx;
        if (lvIdx === -1) {
          preferredQualHeight = 0;
          sl.hls.autoLevelCapping = sl.capIdx >= 0 ? sl.capIdx : -1;
          sl.hls.currentLevel = -1;
        } else {
          preferredQualHeight = (sl.levels[lvIdx] && sl.levels[lvIdx].height) || 0;
          sl.hls.autoLevelCapping = -1;
          sl.hls.currentLevel = lvIdx;
        }
        syncQualityUI();
      };
      qualMenu.appendChild(b);
    };
    mkOpt('自动', -1);
    const sorted = sl.levels.map((lv, i) => ({ lv, i })).sort((a, b) => (b.lv.height || 0) - (a.lv.height || 0));
    for (const it of sorted) {
      const label = it.lv.height ? `${it.lv.height}p` : `${Math.round((it.lv.bitrate || 0) / 1000)}k`;
      mkOpt(label, it.i);
    }
  };

  qualBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    qualMenu.classList.toggle('open');
  });
  window.addEventListener('click', () => qualMenu.classList.remove('open'));

  const post = (obj) => {
    try { window.chrome && window.chrome.webview && window.chrome.webview.postMessage(JSON.stringify(obj)); } catch (e) {}
  };
  const fmt = (sec) => {
    const s = Math.max(0, Math.floor(sec || 0));
    return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  };
  const curSlot = () => (activeIdx !== null ? slots[activeIdx] : null);

  const syncPlayUI = () => {
    const sl = curSlot();
    const paused = !sl || sl.vid.paused || sl.vid.ended;
    playBtn.innerHTML = paused ? ICON_PLAY : ICON_PAUSE;
    centerPlay.classList.toggle('show', !!(sl && sl.started && paused));
  };
  const syncVolUI = () => {
    const v = globalMuted ? 0 : globalVol;
    volBtn.innerHTML = v === 0 ? ICON_MUTE : ICON_VOL;
    volFill.style.width = (v * 100) + '%';
    volThumb.style.left = (v * 100) + '%';
    const sl = curSlot();
    if (sl) { sl.vid.volume = globalVol; sl.vid.muted = globalMuted; }
  };
  const renderBuffered = () => {
    const sl = curSlot();
    if (!sl) { bufContainer.innerHTML = ''; return; }
    const vid = sl.vid;
    const dur = vid.duration;
    if (!dur || !isFinite(dur)) return;
    let html = '';
    for (let i = 0; i < vid.buffered.length; i++) {
      const s = Math.max(0, vid.buffered.start(i) / dur);
      const e = Math.min(1, vid.buffered.end(i) / dur);
      if (e > s) html += `<div class="seek-buf" style="left:${s*100}%;width:${(e-s)*100}%;"></div>`;
    }
    bufContainer.innerHTML = html;
  };
  const updateTimeUI = () => {
    const sl = curSlot();
    if (!sl) return;
    const vid = sl.vid;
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

  const safePlay = (vid) => {
    vid.volume = globalVol;
    vid.muted = globalMuted;
    const pr = vid.play();
    if (pr && pr.catch) {
      pr.catch(() => {
        // 若被自动播放策略拦截带声播放，自动静音保底立即起播
        vid.muted = true;
        globalMuted = true;
        syncVolUI();
        vid.play().catch(() => {});
      });
    }
  };

  const togglePlay = () => {
    const sl = curSlot();
    if (!sl) return;
    if (sl.vid.ended) { sl.vid.currentTime = 0; safePlay(sl.vid); return; }
    if (sl.vid.paused) safePlay(sl.vid); else sl.vid.pause();
  };

  stage.addEventListener('click', (e) => {
    if (e.target === stage || e.target.classList.contains('video-slot') || e.target === centerPlay || centerPlay.contains(e.target)) {
      togglePlay();
    }
  });
  playBtn.addEventListener('click', (e) => { e.stopPropagation(); togglePlay(); });
  stage.addEventListener('wheel', (e) => {
    if (e.deltaY !== 0) {
      e.preventDefault();
      post({type: 'wheel', dy: e.deltaY > 0 ? -120 : 120});
    }
  }, {passive: false});

  const seekAtClientX = (clientX, commit) => {
    const sl = curSlot();
    if (!sl) return;
    const rect = seekWrap.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    seekPlay.style.width = (ratio * 100) + '%';
    seekThumb.style.left = (ratio * 100) + '%';
    if (commit && sl.vid.duration > 0) {
      const target = Math.min(ratio * sl.vid.duration, Math.max(0, sl.vid.duration - 0.25));
      const wasEnded = sl.vid.ended;
      sl.vid.currentTime = target;
      if (wasEnded) safePlay(sl.vid);
    }
  };
  seekWrap.addEventListener('mousedown', (e) => { seekingDrag = true; seekAtClientX(e.clientX, false); });
  window.addEventListener('mousemove', (e) => { if (seekingDrag) seekAtClientX(e.clientX, false); });
  window.addEventListener('mouseup', (e) => { if (seekingDrag) { seekingDrag = false; seekAtClientX(e.clientX, true); } });

  let volDrag = false;
  const setVolAtX = (clientX) => {
    const rect = volWrap.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    globalVol = ratio;
    globalMuted = (ratio === 0);
    if (ratio > 0.05) lastVol = ratio;
    syncVolUI();
  };
  volWrap.addEventListener('mousedown', (e) => { volDrag = true; setVolAtX(e.clientX); });
  window.addEventListener('mousemove', (e) => { if (volDrag) setVolAtX(e.clientX); });
  window.addEventListener('mouseup', () => { volDrag = false; });
  volBtn.addEventListener('click', () => {
    if (globalMuted || globalVol === 0) { globalMuted = false; globalVol = lastVol; }
    else { lastVol = Math.max(0.1, globalVol); globalMuted = true; }
    syncVolUI();
  });

  window.__openSlot = (idx, src, thumb) => {
    if (activeIdx !== null && slots[activeIdx]) {
      slots[activeIdx].vid.pause();
      slots[activeIdx].vid.classList.remove('active');
    }
    clearTimeout(bufTimer);
    bufPill.classList.remove('show');
    activeIdx = idx;

    if (slots[idx]) {
      const sl = slots[idx];
      sl.vid.classList.add('active');
      if (sl.started) {
        posterLayer.classList.add('hidden');
        updateTimeUI();
        if (sl.vid.ended) sl.vid.currentTime = 0;
        safePlay(sl.vid);
      } else {
        posterLayer.classList.remove('hidden');
        if (thumb) { posterImg.src = thumb; posterImg.style.display = 'block'; }
        safePlay(sl.vid);
      }
      syncPlayUI();
      syncVolUI();
      syncQualityUI();
      return;
    }

    const vid = document.createElement('video');
    vid.className = 'video-slot active';
    vid.playsInline = true;
    stage.insertBefore(vid, centerPlay);

    const sl = { vid, hls: null, started: false, levels: [], capIdx: -1, selectedLevel: -1 };
    slots[idx] = sl;

    posterLayer.classList.remove('hidden');
    posterHint.textContent = '正在缓冲视频...';
    if (thumb) { posterImg.src = thumb; posterImg.style.display = 'block'; }
    else { posterImg.style.display = 'none'; }
    seekPlay.style.width = '0%';
    seekThumb.style.left = '0%';
    bufContainer.innerHTML = '';
    timeTxt.textContent = '00:00 / 00:00';

    const markStarted = () => {
      if (sl.started) return;
      sl.started = true;
      if (activeIdx === idx) {
        posterLayer.classList.add('hidden');
        clearTimeout(bufTimer);
        bufPill.classList.remove('show');
        syncPlayUI();
      }
    };

    vid.addEventListener('loadeddata', markStarted);
    vid.addEventListener('playing', () => {
      markStarted();
      if (activeIdx === idx) {
        clearTimeout(bufTimer);
        bufPill.classList.remove('show');
        syncPlayUI();
      }
    });
    vid.addEventListener('pause', () => { if (activeIdx === idx) syncPlayUI(); });
    vid.addEventListener('ended', () => { if (activeIdx === idx) syncPlayUI(); });
    vid.addEventListener('timeupdate', () => { if (activeIdx === idx) updateTimeUI(); });
    vid.addEventListener('progress', () => { if (activeIdx === idx) renderBuffered(); });
    vid.addEventListener('waiting', () => {
      if (activeIdx !== idx || !sl.started) return;
      clearTimeout(bufTimer);
      bufTimer = setTimeout(() => bufPill.classList.add('show'), 220);
    });
    vid.addEventListener('seeked', () => {
      if (activeIdx === idx) {
        clearTimeout(bufTimer);
        bufPill.classList.remove('show');
        updateTimeUI();
      }
    });

    if (src.includes('.m3u8') && window.Hls && Hls.isSupported()) {
      const hls = new Hls({
        autoStartLoad: false,
        startFragPrefetch: true,
        capLevelToPlayerSize: true,
        abrEwmaDefaultEstimate: 2500000,
        abrBandWidthFactor: 0.95,
        abrBandWidthUpFactor: 0.7,
        maxBufferLength: 10,
        maxMaxBufferLength: 60,
        backBufferLength: 90,
        enableWorker: true
      });
      sl.hls = hls;
      hls.loadSource(src);
      hls.attachMedia(vid);
      hls.on(Hls.Events.MANIFEST_PARSED, (ev, data) => {
        const lvls = (data && data.levels) || [];
        sl.levels = lvls;
        let startIdx = -1, startH = -1;
        let capIdx = -1, capH = -1;
        let minIdx = 0, minB = Infinity;
        let prefIdx = -1;
        for (let i = 0; i < lvls.length; i++) {
          const lv = lvls[i];
          const h = lv.height || 0;
          const b = lv.bitrate || 0;
          if (b > 0 && b < minB) { minB = b; minIdx = i; }
          if (h > 0 && h <= 760 && h > capH) { capH = h; capIdx = i; }
          if (h > 0 && h <= 540 && h > startH) { startH = h; startIdx = i; }
          if (preferredQualHeight > 0 && h === preferredQualHeight) { prefIdx = i; }
        }
        if (startIdx < 0) startIdx = minIdx;
        sl.capIdx = capIdx;
        if (prefIdx >= 0) {
          sl.selectedLevel = prefIdx;
          hls.autoLevelCapping = -1;
          hls.currentLevel = prefIdx;
        } else {
          sl.selectedLevel = -1;
          if (capIdx >= 0) hls.autoLevelCapping = capIdx;
          hls.startLevel = startIdx;
          hls.currentLevel = -1;
        }
        hls.startLoad();
        safePlay(vid);
        if (activeIdx === idx) syncQualityUI();
      });
      hls.on(Hls.Events.LEVEL_SWITCHED, () => {
        if (activeIdx === idx && sl.selectedLevel === -1) syncQualityUI();
      });
      hls.on(Hls.Events.ERROR, (ev, data) => {
        if (data.fatal && !sl.started && activeIdx === idx) {
          posterHint.textContent = '视频缓冲失败，可滚轮切换下一个';
        }
      });
    } else {
      vid.src = src;
      safePlay(vid);
    }
    syncPlayUI();
    syncVolUI();
    syncQualityUI();
  };

  window.__pauseActive = () => {
    const sl = curSlot();
    if (sl && !sl.vid.paused) sl.vid.pause();
  };
  window.__togglePlay = togglePlay;
  window.__destroyAll = () => {
    clearTimeout(bufTimer);
    for (const k of Object.keys(slots)) {
      const sl = slots[k];
      try { sl.vid.pause(); } catch (e) {}
      try { if (sl.hls) sl.hls.destroy(); } catch (e) {}
      try { sl.vid.removeAttribute('src'); sl.vid.load(); sl.vid.remove(); } catch (e) {}
      delete slots[k];
    }
    activeIdx = null;
  };

  syncPlayUI();
  syncVolUI();
  post({type: 'ready'});
})();
</script>
</body>
</html>
"""


def _proxy_session() -> requests.Session:
    s = getattr(_PROXY_TLS, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0"})
        ad = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        s.mount("https://", ad)
        s.mount("http://", ad)
        _PROXY_TLS.s = s
    return s


def _cache_put(url: str, data: bytes, ctype: str) -> None:
    global _HLS_MEM_BYTES
    if len(data) > 12 * 1024 * 1024:
        return
    with _HLS_CACHE_LOCK:
        if url in _HLS_MEM_CACHE:
            old, _ = _HLS_MEM_CACHE.pop(url)
            _HLS_MEM_BYTES -= len(old)
        _HLS_MEM_CACHE[url] = (data, ctype)
        _HLS_MEM_BYTES += len(data)
        while _HLS_MEM_BYTES > _HLS_MEM_LIMIT and _HLS_MEM_CACHE:
            _, (old, _) = _HLS_MEM_CACHE.popitem(last=False)
            _HLS_MEM_BYTES -= len(old)


def _rewrite_m3u8(text: str, base_url: str, port: int) -> bytes:
    lines = text.splitlines()
    out = []
    segs: List[str] = []
    uri_re = re.compile(r'URI="([^"]+)"')

    def _to_proxy(abs_u: str) -> str:
        return f"http://127.0.0.1:{port}/proxy?url={quote(abs_u, safe='')}"

    for ln in lines:
        st = ln.strip()
        if not st:
            out.append(ln)
            continue
        if st.startswith("#"):
            if 'URI="' in st:
                def _rep(m):
                    abs_u = urljoin(base_url, m.group(1))
                    if "#EXT-X-MAP" in st:
                        segs.insert(0, abs_u)
                    return f'URI="{_to_proxy(abs_u)}"'
                out.append(uri_re.sub(_rep, ln))
            else:
                out.append(ln)
        else:
            abs_u = urljoin(base_url, st)
            if ".m3u8" not in abs_u:
                segs.append(abs_u)
            out.append(_to_proxy(abs_u))

    if len(segs) > 1:
        with _HLS_CACHE_LOCK:
            for i, su in enumerate(segs):
                _HLS_NEXT_SEGS[su] = segs[i + 1 : i + 3]
    return "\n".join(out).encode("utf-8")


def _fetch_raw(url: str) -> Tuple[bytes, str]:
    r = _proxy_session().get(url, timeout=12)
    r.raise_for_status()
    ctype = r.headers.get("Content-Type", "application/octet-stream")
    return r.content, ctype


def _get_or_fetch(url: str, port: int, trigger_next: bool = True) -> Tuple[bytes, str]:
    with _HLS_CACHE_LOCK:
        hit = _HLS_MEM_CACHE.get(url)
        if hit:
            _HLS_MEM_CACHE.move_to_end(url)
            fut = None
        else:
            fut = _HLS_INFLIGHT.get(url)
            if fut is None:
                fut = _HLS_POOL.submit(_fetch_raw, url)
                _HLS_INFLIGHT[url] = fut
        next_urls = list(_HLS_NEXT_SEGS.get(url, [])) if trigger_next else []

    for nu in next_urls:
        _schedule_prefetch(nu)

    if hit:
        return hit

    try:
        raw, ctype = fut.result(timeout=15)
    finally:
        with _HLS_CACHE_LOCK:
            if _HLS_INFLIGHT.get(url) is fut:
                _HLS_INFLIGHT.pop(url, None)

    if ".m3u8" in url or "mpegurl" in ctype.lower():
        rewritten = _rewrite_m3u8(raw.decode("utf-8", errors="replace"), url, port)
        ctype = "application/vnd.apple.mpegurl; charset=utf-8"
        _cache_put(url, rewritten, ctype)
        return rewritten, ctype
    _cache_put(url, raw, ctype)
    return raw, ctype


def _schedule_prefetch(url: str) -> None:
    if not url:
        return
    with _HLS_CACHE_LOCK:
        if url in _HLS_MEM_CACHE or url in _HLS_INFLIGHT:
            return
        fut = _HLS_POOL.submit(_fetch_raw, url)
        _HLS_INFLIGHT[url] = fut

    def _done(f: Future) -> None:
        try:
            raw, ctype = f.result()
            _cache_put(url, raw, ctype)
        except Exception:
            pass
        finally:
            with _HLS_CACHE_LOCK:
                if _HLS_INFLIGHT.get(url) is f:
                    _HLS_INFLIGHT.pop(url, None)

    fut.add_done_callback(_done)


def prefetch_hls_video(hls_url: str) -> None:
    """在详情页加载完成后，后台静默预热首部清单与前 2 个分片进本地内存代理。"""
    if not hls_url or ".m3u8" not in hls_url:
        return

    def _job() -> None:
        try:
            port = _ensure_http_server()
            master_bytes, _ = _get_or_fetch(hls_url, port, trigger_next=False)
            master_raw = _proxy_session().get(hls_url, timeout=8).text if not master_bytes else None
            # 直接用原始 master 解析 480p 视频流与音轨流
            with _HLS_CACHE_LOCK:
                pass
            txt = requests.get(hls_url, timeout=8).text if master_raw is None else master_raw
            m_aud = re.search(r'#EXT-X-MEDIA:TYPE=AUDIO[^#]*URI="([^"]+)"', txt)
            streams = re.findall(r"#EXT-X-STREAM-INF:([^\n]+)\n([^\n]+)", txt)
            vid_rel = ""
            for info, uri in streams:
                if "x480" in info or "x360" in info:
                    vid_rel = uri.strip()
                    break
            if not vid_rel and streams:
                vid_rel = streams[-1][1].strip()
            for rel in (vid_rel, m_aud.group(1) if m_aud else ""):
                if rel:
                    sub_url = urljoin(hls_url, rel)
                    _get_or_fetch(sub_url, port, trigger_next=False)
                    with _HLS_CACHE_LOCK:
                        for seg_u in list(_HLS_NEXT_SEGS.keys()):
                            if seg_u.startswith(sub_url.rsplit("/", 1)[0]):
                                pass
                    # 预取该列表的前 2 个分片
                    sub_txt = _proxy_session().get(sub_url, timeout=8).text
                    cnt = 0
                    m_map = re.search(r'#EXT-X-MAP:URI="([^"]+)"', sub_txt)
                    if m_map:
                        _schedule_prefetch(urljoin(sub_url, m_map.group(1)))
                    for ln in sub_txt.splitlines():
                        st = ln.strip()
                        if st and not st.startswith("#"):
                            _schedule_prefetch(urljoin(sub_url, st))
                            cnt += 1
                            if cnt >= 2:
                                break
        except Exception:
            pass

    _HLS_POOL.submit(_job)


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
                u = urlparse(self.path)
                if u.path == "/hls.min.js":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/javascript; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(_HLS_JS_BYTES or b"")
                elif u.path == "/player.html":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_bytes)
                elif u.path == "/proxy":
                    qs = parse_qs(u.query)
                    target = (qs.get("url") or [""])[0]
                    if not target.startswith(("http://", "https://")):
                        self.send_response(400)
                        self.end_headers()
                        return
                    try:
                        data, ctype = _get_or_fetch(target, _HTTP_PORT or 0, trigger_next=True)
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Access-Control-Allow-Origin", "*")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                        pass
                    except Exception:
                        try:
                            self.send_response(502)
                            self.end_headers()
                        except Exception:
                            pass
                elif u.path == "/cmd_pull":
                    with _IPC_LOCK:
                        cmds = list(_IPC_CMDS)
                        _IPC_CMDS.clear()
                    body = json.dumps(cmds).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self) -> None:
                u = urlparse(self.path)
                if u.path == "/event":
                    try:
                        ln = int(self.headers.get("Content-Length", "0"))
                        raw = self.rfile.read(ln) if ln > 0 else b"{}"
                        ev = json.loads(raw.decode("utf-8"))
                        with _IPC_LOCK:
                            _IPC_EVENTS.append(ev)
                    except Exception:
                        pass
                    self.send_response(204)
                    self.end_headers()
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


def _acquire_shared_env(cb_fn: Callable[[int, Optional[int]], None]) -> None:
    global _SHARED_ENV_PTR, _ENV_CREATING
    if _SHARED_ENV_PTR:
        cb_fn(0, _SHARED_ENV_PTR)
        return
    _ENV_WAITERS.append(cb_fn)
    if _ENV_CREATING:
        return
    _ENV_CREATING = True
    loader = _get_wv2_loader()
    for old_dir in DEFAULT_CACHE_DIR.glob("wv2_*"):
        if old_dir.is_dir():
            try:
                shutil.rmtree(old_dir, ignore_errors=True)
            except Exception:
                pass
    udir = DEFAULT_CACHE_DIR / f"wv2_{os.getpid()}"
    udir.mkdir(parents=True, exist_ok=True)

    def _on_done(hr: int, env_ptr: int) -> None:
        global _SHARED_ENV_PTR, _ENV_CREATING
        _ENV_CREATING = False
        if hr == 0 and env_ptr:
            _vcall(env_ptr, 1, ctypes.c_ulong)(env_ptr)
            _SHARED_ENV_PTR = env_ptr
        waiters = list(_ENV_WAITERS)
        _ENV_WAITERS.clear()
        for w in waiters:
            try:
                w(hr, env_ptr)
            except Exception:
                pass

    cb = _ComCallback(_on_done, ctypes.HRESULT)
    _ENV_KEEPALIVE_CBS.append(cb)
    loader.CreateCoreWebView2EnvironmentWithOptions(None, str(udir), None, cb.ptr)


def ensure_player_server() -> int:
    """在主进程仅启动本地 HTTP 预取代理，不加载 WebView2 COM，完全隔离避免主界面卡死。"""
    return _ensure_http_server()


def warmup_webview2() -> None:
    """仅预热本地 HTTP 服务，不再在主进程初始化 WebView2 COM。"""
    try:
        _ensure_http_server()
    except Exception:
        pass


class WebViewVideoWidget(QWidget):
    """基于单个 Edge WebView2 + hls.js 多槽位池的超轻量 Steam 经典播放器。"""

    wheel_scrolled = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None, port: Optional[int] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setMinimumSize(320, 240)
        self.setStyleSheet("background-color: #090C12; border-radius: 12px;")
        self._port = port
        self._ctrl_ptr: Optional[int] = None
        self._wv_ptr: Optional[int] = None
        self._page_ready = False
        self._pending_open: Optional[tuple] = None
        self._cbs = []
        self._closed = False
        _acquire_shared_env(self._on_env_ready)

    def _on_env_ready(self, hr: int, env_ptr: Optional[int]) -> None:
        if self._closed or sip.isdeleted(self) or hr != 0 or not env_ptr:
            return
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
        port = self._port or _ensure_http_server()
        _vcall(self._wv_ptr, 5, ctypes.HRESULT, wintypes.LPCWSTR)(self._wv_ptr, f"http://127.0.0.1:{port}/player.html")

    def _on_web_message(self, _sender, args) -> None:
        if self._closed or sip.isdeleted(self) or not args:
            return
        s_ptr = wintypes.LPWSTR()
        hr = _vcall(args, 5, ctypes.HRESULT, ctypes.POINTER(wintypes.LPWSTR))(args, ctypes.byref(s_ptr))
        if hr == 0 and s_ptr.value:
            try:
                data = json.loads(s_ptr.value)
                t = data.get("type")
                if t == "ready":
                    self._page_ready = True
                    if self._pending_open:
                        idx, url, thumb = self._pending_open
                        self._pending_open = None
                        self.open_slot(idx, url, thumb)
                elif t == "wheel":
                    self.wheel_scrolled.emit(int(data.get("dy", 0)))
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

    def exec_js(self, script: str) -> None:
        if self._wv_ptr and not self._closed:
            _vcall(self._wv_ptr, 29, ctypes.HRESULT, wintypes.LPCWSTR, ctypes.c_void_p)(self._wv_ptr, script, None)

    def open_slot(self, idx: int, url: str, thumb: str = "") -> None:
        if not self._page_ready or not self._wv_ptr or self._closed:
            self._pending_open = (idx, url, thumb)
            return
        play_src = url
        if ".m3u8" in url and url.startswith(("http://", "https://")):
            port = self._port or _ensure_http_server()
            play_src = f"http://127.0.0.1:{port}/proxy?url={quote(url, safe='')}"
        self.exec_js(f"window.__openSlot && window.__openSlot({int(idx)}, {json.dumps(play_src)}, {json.dumps(thumb)})")

    def pause_video(self) -> None:
        self.exec_js("window.__pauseActive && window.__pauseActive()")

    def toggle_play(self) -> None:
        self.exec_js("window.__togglePlay && window.__togglePlay()")

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._wv_ptr:
            try:
                _vcall(self._wv_ptr, 29, ctypes.HRESULT, wintypes.LPCWSTR, ctypes.c_void_p)(
                    self._wv_ptr, "window.__destroyAll && window.__destroyAll()", None
                )
            except Exception:
                pass
        ctrl = self._ctrl_ptr
        self._ctrl_ptr = None
        self._wv_ptr = None
        cbs = list(self._cbs)
        self._cbs.clear()
        if ctrl:
            try:
                _vcall(ctrl, 4, ctypes.HRESULT, wintypes.BOOL)(ctrl, False)
            except Exception:
                pass
            # 延后到 Qt 关闭与焦点切换事件完全结束后再释放 COM 控制器，避免跨进程 SendMessage 死锁
            from PyQt5.QtCore import QTimer

            def _deferred_close():
                try:
                    _vcall(ctrl, 24, ctypes.HRESULT)(ctrl)
                    _vcall(ctrl, 2, ctypes.c_ulong)(ctrl)
                except Exception:
                    pass
                cbs.clear()

            QTimer.singleShot(80, _deferred_close)
