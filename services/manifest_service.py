import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Set, Tuple

import requests

from config import config

MANIFEST_LOG_PATTERN = re.compile(
    r"CDepotDownloadMgr::BYldRequestDepotManifest\(App:\s*(\d+),\s*Depot:\s*(\d+),\s*Manifest:\s*(\d+),\s*branch:\s*([^)]*)\)"
)


class ManifestController:
    """Steam 日志实时监控与 ManifestHub 清单自动下载控制器。"""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._seen: Set[Tuple[str, str, str]] = set()
        self.running = False

    def start(self, api_key: str, log_cb: Callable[[str], None], state_cb: Callable[[bool], None]) -> Tuple[bool, str]:
        if self.running:
            return False, "监控已在运行中"
        steam_path = config.steam_path
        if not steam_path or not os.path.isdir(steam_path):
            return False, "未找到有效的 Steam 安装路径"
        if not api_key.strip():
            return False, "请先填写 ManifestHub API Key"

        self._stop_event.clear()
        self.running = True
        state_cb(True)
        self._thread = threading.Thread(
            target=self._monitor_loop,
            args=(Path(steam_path), api_key.strip(), log_cb, state_cb),
            daemon=True,
        )
        self._thread.start()
        return True, "清单监控已启动"

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False

    def _monitor_loop(
        self,
        steam_dir: Path,
        api_key: str,
        log_cb: Callable[[str], None],
        state_cb: Callable[[bool], None],
    ) -> None:
        log_file = steam_dir / "logs" / "content_log.txt"
        depotcache_dir = steam_dir / "depotcache"
        depotcache_dir.mkdir(parents=True, exist_ok=True)

        log_cb("[+] 开始实时监控 Steam 日志...")
        log_cb(f"[*] 日志路径: {log_file}")
        log_cb("[系统] 提示: 请确保 Steam 以 -dev -console 参数启动，并在 Steam 中开始下载游戏")

        last_pos = log_file.stat().st_size if log_file.is_file() else 0

        try:
            while not self._stop_event.is_set():
                if log_file.is_file():
                    cur_size = log_file.stat().st_size
                    if cur_size < last_pos:
                        last_pos = 0
                    if cur_size > last_pos:
                        with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
                            f.seek(last_pos)
                            chunk = f.read()
                            last_pos = f.tell()
                        for match in MANIFEST_LOG_PATTERN.finditer(chunk):
                            if self._stop_event.is_set():
                                break
                            app_id, depot_id, manifest_id, branch = match.groups()
                            key = (app_id, depot_id, manifest_id)
                            if key in self._seen:
                                continue
                            self._seen.add(key)
                            log_cb(f"[+] 发现新清单: App {app_id} | Depot {depot_id} | Manifest {manifest_id} ({branch})")
                            self._download_manifest(depotcache_dir, api_key, depot_id, manifest_id, log_cb)
                self._stop_event.wait(0.8)
        finally:
            self.running = False
            state_cb(False)
            log_cb("[*] 清单监控已停止")

    def _download_manifest(
        self,
        depotcache_dir: Path,
        api_key: str,
        depot_id: str,
        manifest_id: str,
        log_cb: Callable[[str], None],
    ) -> None:
        urls = [
            f"https://api.manifesthub1.filegear-sg.me/manifest?apikey={api_key}&depotid={depot_id}&manifestid={manifest_id}",
            f"https://api.manifesthub2.filegear-sg.me/manifest?apikey={api_key}&depotid={depot_id}&manifestid={manifest_id}",
        ]
        target = depotcache_dir / f"{depot_id}_{manifest_id}.manifest"
        if target.is_file():
            log_cb(f"[*] 清单已存在，跳过: {target.name}")
            return
        log_cb(f"[*] 开始下载: Depot {depot_id} -> {target.name}")
        for attempt in range(1, 4):
            for idx, url in enumerate(urls, 1):
                if self._stop_event.is_set():
                    log_cb(f"[!] 下载已取消: {depot_id}_{manifest_id}")
                    return
                try:
                    resp = requests.get(url, timeout=20)
                    resp.raise_for_status()
                    if len(resp.content) < 32:
                        raise ValueError("返回内容过小，可能 API Key 无效或清单不存在")
                    target.write_bytes(resp.content)
                    log_cb(f"[+] 下载成功 (线路{idx}): {target.name} ({len(resp.content)} bytes)")
                    return
                except Exception as exc:
                    log_cb(f"[-] 第 {attempt} 次下载(线路{idx})失败: {exc}")
            time.sleep(1.0)


manifest_controller = ManifestController()
