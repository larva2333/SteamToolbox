import json
import os
import re
import subprocess
import time
import winreg
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from config import DEFAULT_CACHE_DIR, config

STEAMTOOLS_REG_PATH = r"Software\Valve\Steamtools"


def check_steamtools_kernel(steam_path: Optional[str] = None) -> Dict[str, bool]:
    """检测 Steam 根目录是否存在 xinput1_4.dll 与 steam.cfg。"""
    sp = steam_path or config.steam_path
    if not sp or not os.path.isdir(sp):
        return {"valid_path": False, "has_kernel": False, "has_steam_cfg": False}
    root = Path(sp)
    return {
        "valid_path": True,
        "has_kernel": (root / "xinput1_4.dll").is_file(),
        "has_steam_cfg": (root / "steam.cfg").is_file(),
    }


def get_steamtools_status() -> Tuple[bool, bool]:
    """读取 Steamtools 注册表解锁模式与始终解锁状态。"""
    unlock_active = False
    always_unlock = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STEAMTOOLS_REG_PATH) as key:
            for attr, target in (("ActivateUnlockMode", "unlock"), ("AlwaysStayUnlocked", "always")):
                try:
                    val, _ = winreg.QueryValueEx(key, attr)
                    is_on = str(val).strip().lower() in ("true", "1", "yes")
                    if target == "unlock":
                        unlock_active = is_on
                    else:
                        always_unlock = is_on
                except OSError:
                    pass
    except OSError:
        pass
    return unlock_active, always_unlock


def set_steamtools_status(activate_unlock: Optional[bool] = None, always_unlock: Optional[bool] = None) -> bool:
    """设置 Steamtools 注册表状态。"""
    try:
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, STEAMTOOLS_REG_PATH)
        with key:
            if activate_unlock is not None:
                winreg.SetValueEx(key, "ActivateUnlockMode", 0, winreg.REG_SZ, "true" if activate_unlock else "false")
            if always_unlock is not None:
                winreg.SetValueEx(key, "AlwaysStayUnlocked", 0, winreg.REG_SZ, "true" if always_unlock else "false")
        return True
    except OSError:
        return False


def restart_steam(steam_path: Optional[str] = None) -> Tuple[bool, str]:
    """关闭并重启 Steam 客户端。"""
    sp = steam_path or config.steam_path
    if not sp or not os.path.isdir(sp):
        return False, "未找到有效的 Steam 安装路径"
    steam_exe = Path(sp) / "steam.exe"
    if not steam_exe.is_file():
        return False, f"未在 {sp} 找到 steam.exe"

    subprocess.run(["taskkill", "/F", "/IM", "steam.exe"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(1.2)
    subprocess.Popen([str(steam_exe)], cwd=str(sp))
    return True, "Steam 客户端已重启"


def get_stplugin_dir(steam_path: Optional[str] = None) -> Optional[Path]:
    sp = steam_path or config.steam_path
    if not sp or not os.path.isdir(sp):
        return None
    d = Path(sp) / "config" / "stplug-in"
    d.mkdir(parents=True, exist_ok=True)
    return d


def scan_local_library(steam_path: Optional[str] = None) -> List[Dict]:
    """扫描 Steam/config/stplug-in/*.lua 已入库游戏列表。"""
    st_dir = get_stplugin_dir(steam_path)
    if not st_dir or not st_dir.exists():
        return []

    meta_cache: Dict[str, Dict[str, str]] = {}
    meta_file = DEFAULT_CACHE_DIR / "app_meta_cache.json"
    if meta_file.is_file():
        try:
            meta_cache = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            meta_cache = {}

    results: List[Dict] = []
    for lua_file in sorted(st_dir.glob("*.lua"), key=lambda p: p.stat().st_mtime, reverse=True):
        stem = lua_file.stem
        if not stem.isdigit():
            continue
        appid = stem
        name = f"App {appid}"
        try:
            text = lua_file.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"--\s*游戏名称[:：]\s*(.+)", text)
            if not m:
                m = re.search(r"--\s*主游戏[:：]?\s*(.+)", text)
            if m:
                parsed = m.group(1).strip()
                if parsed:
                    name = parsed
        except Exception:
            pass
        cached_meta = meta_cache.get(appid, {})
        if name.startswith(("App ", "APPID:")) and cached_meta.get("name"):
            name = cached_meta["name"]
        stat = lua_file.stat()
        results.append(
            {
                "appid": appid,
                "name": name,
                "lua_path": str(lua_file),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "header_image": cached_meta.get("header_image", ""),
            }
        )
    return results


def delete_lua_file(appid: str, steam_path: Optional[str] = None) -> bool:
    st_dir = get_stplugin_dir(steam_path)
    if not st_dir:
        return False
    target = st_dir / f"{appid}.lua"
    if target.is_file():
        target.unlink()
        return True
    return False
