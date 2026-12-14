import json
import os
import re
import subprocess
import zipfile
from html import unescape
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from config import BIN_DIR, config

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://flingtrainer.com/",
}


def get_cache_file() -> Path:
    return config.trainer_dir / "trainers_cache.json"


def load_cached_trainers() -> List[Dict[str, str]]:
    cf = get_cache_file()
    if cf.is_file():
        try:
            data = json.loads(cf.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def sync_fling_trainers() -> List[Dict[str, str]]:
    """从 FLiNG 官网抓取全量修改器目录并缓存到本地。"""
    resp = requests.get("https://flingtrainer.com/all-trainers-a-z/", headers=HEADERS, timeout=20)
    resp.raise_for_status()
    html = resp.text

    # 匹配 <a href="https://flingtrainer.com/trainer/...">Title</a>
    pattern = re.compile(
        r'<a[^>]+href=["\'](https://flingtrainer\.com/trainer/[^"\']+)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    items: List[Dict[str, str]] = []
    seen = set()
    for url, raw_title in pattern.finditer(html):
        title = unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
        if not title or url in seen:
            continue
        seen.add(url)
        items.append({"name": title, "url": url, "version": "Latest"})

    if items:
        get_cache_file().write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return items


def search_trainers(query: str) -> List[Dict[str, str]]:
    data = load_cached_trainers()
    q = query.strip().lower()
    if not q:
        return data[:100]
    tokens = [t for t in q.split() if t]
    matched = [
        item
        for item in data
        if all(t in item.get("name", "").lower() for t in tokens)
    ]
    return matched[:150]


def _resolve_download_url(trainer_page_url: str) -> Optional[str]:
    resp = requests.get(trainer_page_url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    html = resp.text

    for pat in (
        r'["\'](https?://[^"\']*flingtrainer[^"\']*\.(?:zip|rar|7z)[^"\']*)["\']',
        r'["\'](https?://archive\.flingtrainer\.com/[^"\']+)["\']',
        r'href=["\'](https?://[^"\']*download[^"\']*\.(?:zip|rar|7z)[^"\']*)["\']',
        r'href=["\'](https?://flingtrainer\.com/files/[^"\']+)["\']',
    ):
        m = re.search(pat, html, re.IGNORECASE)
        if m:
            return unescape(m.group(1))
    return None


def find_local_trainer_exe(game_name: str) -> Optional[Path]:
    safe = re.sub(r'[<>:"/\\|?*]', "_", game_name).strip()
    folder = config.trainer_dir / safe
    if not folder.is_dir():
        return None
    exes = list(folder.rglob("*.exe"))
    return exes[0] if exes else None


def download_and_extract_trainer(game_name: str, page_url: str) -> Tuple[bool, str]:
    dl_url = _resolve_download_url(page_url)
    if not dl_url:
        return False, "未能从修改器页面解析到有效下载链接"

    safe = re.sub(r'[<>:"/\\|?*]', "_", game_name).strip()
    target_dir = config.trainer_dir / safe
    target_dir.mkdir(parents=True, exist_ok=True)

    resp = requests.get(dl_url, headers=HEADERS, timeout=45, allow_redirects=True)
    resp.raise_for_status()

    ext = ".rar"
    low_url = resp.url.lower()
    if ".zip" in low_url:
        ext = ".zip"
    elif ".7z" in low_url:
        ext = ".7z"

    archive_path = target_dir / f"trainer{ext}"
    archive_path.write_bytes(resp.content)

    if ext == ".zip":
        with zipfile.ZipFile(archive_path, "r") as zf:
            zf.extractall(target_dir)
    else:
        unrar = BIN_DIR / "UnRAR.exe"
        if not unrar.is_file():
            return False, f"缺少解压工具 UnRAR.exe，压缩包已保存至 {archive_path}"
        subprocess.run(
            [str(unrar), "x", "-o+", "-y", str(archive_path), str(target_dir)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    exe = find_local_trainer_exe(game_name)
    if exe:
        return True, f"下载并解压完成：{exe.name}"
    return True, f"已下载至 {target_dir}"


def launch_trainer(game_name: str) -> Tuple[bool, str]:
    exe = find_local_trainer_exe(game_name)
    if not exe:
        return False, "本地尚未下载该修改器，请先下载"
    subprocess.Popen([str(exe)], cwd=str(exe.parent))
    return True, f"已启动修改器: {exe.name}"
