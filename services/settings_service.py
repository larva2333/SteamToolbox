import io
import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import requests

from config import IMAGE_CACHE_DIR, WALLPAPER_CACHE_DIR, config

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
}


def _stream_download(
    url: str,
    fname: str,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    timeout: int = 30,
) -> bytes:
    resp = requests.get(url, headers=HEADERS, timeout=timeout, stream=True)
    resp.raise_for_status()
    total = int(resp.headers.get("Content-Length") or 0)
    downloaded = 0
    chunks = []
    for chunk in resp.iter_content(chunk_size=65536):
        if not chunk:
            continue
        chunks.append(chunk)
        downloaded += len(chunk)
        if progress_cb:
            if total > 0:
                pct = min(100, int(downloaded * 100 / total))
                text = f"正在下载 {fname}: {downloaded / 1024 / 1024:.2f} MB / {total / 1024 / 1024:.2f} MB ({pct}%)"
            else:
                pct = 0
                text = f"正在下载 {fname}: {downloaded / 1024 / 1024:.2f} MB..."
            progress_cb(pct, text)
    return b"".join(chunks)


def _get_remote_meta(url: str) -> Dict[str, str]:
    try:
        resp = requests.head(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if resp.status_code == 200:
            return {
                "etag": resp.headers.get("ETag", "").strip(),
                "last_modified": resp.headers.get("Last-Modified", "").strip(),
                "content_length": resp.headers.get("Content-Length", "").strip(),
            }
    except Exception:
        pass
    return {}


def download_keys_and_tokens(
    log_cb: Callable[[str], None],
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Tuple[bool, str]:
    """
    手动流式下载 depotkeys.json 与 appaccesstokens.json 到配置的 keys_dir：
    1. 通过 HEAD 请求比对 ETag / Last-Modified 检测是否已是最新，避免重复下载；
    2. 校验 JSON 非空后先写入 .tmp 临时文件，全部成功后原子替换，失败绝不清空已有文件。
    """
    target_dir = config.keys_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    items = (
        ("depotkeys.json", "https://api.993499094.xyz/depotkeys.json"),
        ("appaccesstokens.json", "https://api.993499094.xyz/appaccesstokens.json"),
    )

    sync_meta = config.data.setdefault("keys_sync_meta", {})
    dir_key = str(target_dir.resolve())
    saved_meta = sync_meta.get(dir_key, {})

    if progress_cb:
        progress_cb(0, "正在检查云端密钥版本...")
    log_cb("正在检查云端密钥与 Token 是否为最新版本...")

    remote_metas: Dict[str, Dict[str, str]] = {}
    to_download = []
    for fname, url in items:
        local_file = target_dir / fname
        rmeta = _get_remote_meta(url)
        remote_metas[fname] = rmeta
        lmeta = saved_meta.get(fname, {})

        local_ok = local_file.is_file() and local_file.stat().st_size > 10
        same_etag = bool(rmeta.get("etag") and rmeta.get("etag") == lmeta.get("etag"))
        same_lm = bool(rmeta.get("last_modified") and rmeta.get("last_modified") == lmeta.get("last_modified"))

        if local_ok and (same_etag or (not rmeta.get("etag") and same_lm)):
            log_cb(f"[*] {fname} 已是最新版本，跳过下载")
        else:
            to_download.append((fname, url))

    if not to_download:
        if progress_cb:
            progress_cb(100, "当前密钥与 Token 已是最新，无需更新")
        return True, "当前密钥与 Token 已是最新，无需重复下载"

    staged_files = []  # (tmp_path, out_path, fname, count)
    try:
        for fname, url in to_download:
            log_cb(f"正在连接下载 {fname} ...")
            if progress_cb:
                progress_cb(0, f"正在连接 {fname}...")
            raw = _stream_download(url, fname, progress_cb=progress_cb, timeout=45)
            if progress_cb:
                progress_cb(100, f"正在校验并写入临时文件 {fname}...")

            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict) or len(data) == 0:
                raise ValueError(f"{fname} 返回内容为空或格式无效，已中止替换以保护本地文件")

            out_path = target_dir / fname
            tmp_path = target_dir / f"{fname}.tmp"
            tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            staged_files.append((tmp_path, out_path, fname, len(data)))

        # 全部校验并落盘成功后，原子替换正式文件
        results = []
        new_dir_meta = dict(saved_meta)
        for tmp_path, out_path, fname, count in staged_files:
            os.replace(tmp_path, out_path)
            if remote_metas.get(fname):
                new_dir_meta[fname] = remote_metas[fname]
            log_cb(f"[+] {fname} 更新成功（{count} 条记录）-> {out_path}")
            results.append(f"{fname}: {count}条")

        sync_meta[dir_key] = new_dir_meta
        config.save()
        return True, f"下载完成 ({', '.join(results)})，已保存至: {target_dir}"

    except Exception as exc:
        log_cb(f"[-] 更新失败（本地已有文件未受影响）: {exc}")
        return False, f"更新失败（原有文件已保留）: {exc}"
    finally:
        for fname, _ in items:
            tmp_path = target_dir / f"{fname}.tmp"
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass


def download_steamtools_kernel(
    log_cb: Callable[[str], None],
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Tuple[bool, str]:
    """下载 Steamtools 内核 DLL (xinput1_4.dll) 并解压到 Steam 根目录。"""
    sp = config.steam_path
    if not sp or not os.path.isdir(sp):
        return False, "未找到有效的 Steam 安装路径，请先设置 Steam 路径"

    url = "https://gitee.com/biaogeNB/SteamToolbox/raw/master/DLL.zip"
    log_cb(f"正在下载 Steamtools 内核: {url}")
    raw = _stream_download(url, "DLL.zip", progress_cb=progress_cb, timeout=30)

    steam_dir = Path(sp)
    extracted = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for member in zf.namelist():
            if member.endswith("/"):
                continue
            filename = Path(member).name
            if not filename:
                continue
            target = steam_dir / filename
            target.write_bytes(zf.read(member))
            extracted.append(filename)
            log_cb(f"[+] 已解压: {target}")

    return True, f"内核安装完成 ({', '.join(extracted)})"


def get_cache_stats() -> Dict[str, Tuple[int, int]]:
    """返回各类缓存的文件数与总字节数。"""
    def _dir_size(d: Path) -> Tuple[int, int]:
        if not d.exists():
            return 0, 0
        files = [p for p in d.rglob("*") if p.is_file()]
        return len(files), sum(p.stat().st_size for p in files)

    return {
        "images": _dir_size(IMAGE_CACHE_DIR),
        "wallpapers": _dir_size(WALLPAPER_CACHE_DIR),
    }


def clear_cache(clear_images: bool = True, clear_wallpapers: bool = False) -> None:
    if clear_images and IMAGE_CACHE_DIR.exists():
        shutil.rmtree(IMAGE_CACHE_DIR, ignore_errors=True)
        IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if clear_wallpapers and WALLPAPER_CACHE_DIR.exists():
        shutil.rmtree(WALLPAPER_CACHE_DIR, ignore_errors=True)
        WALLPAPER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        config.data["wallpaper_path"] = ""
        config.save()
