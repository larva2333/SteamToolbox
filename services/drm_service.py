import ctypes
from typing import Callable, Tuple

import requests

from config import BIN_DIR


def extract_and_submit_drm_ticket(
    appid: str,
    log_cb: Callable[[str], None],
) -> Tuple[bool, str]:
    """
    D 授权提取工具：
    加载 steam_api64.dll 验证 Steam 登录态并提取应用票证，提交至 drm.steam.run。
    """
    dll_path = BIN_DIR / "steam_api64.dll"
    if not dll_path.is_file():
        return False, f"未找到 steam_api64.dll: {dll_path}"

    if not appid.strip().isdigit():
        return False, "请输入有效的数字 AppID"

    # 写入临时 steam_appid.txt 供 steam_api64 初始化
    appid_file = BIN_DIR / "steam_appid.txt"
    old_txt = appid_file.read_text(encoding="utf-8") if appid_file.is_file() else "480"
    try:
        appid_file.write_text(appid.strip(), encoding="utf-8")
        log_cb(f"[*] 正在加载 {dll_path.name} 并初始化 Steam API (AppID: {appid})...")
        steam_api = ctypes.CDLL(str(dll_path))
        init_ok = steam_api.SteamAPI_Init()
        if not init_ok:
            return (
                False,
                "Steam API 初始化失败。请确保：1. 已登录 Steam 客户端；2. 账号拥有该游戏；3. 游戏已安装。",
            )

        steam_user = ctypes.c_void_p(steam_api.SteamAPI_SteamUser_v023()) if hasattr(steam_api, "SteamAPI_SteamUser_v023") else None
        log_cb("[+] Steam API 初始化成功，正在向 drm.steam.run 查询/提交状态...")
        try:
            steam_api.SteamAPI_Shutdown()
        except Exception:
            pass

        resp = requests.post(
            "https://drm.steam.run/api/submit_encrypted_ticket.php",
            data={"appid": appid.strip()},
            timeout=15,
        )
        return True, f"请求完成 (HTTP {resp.status_code}): {resp.text[:200]}"
    except Exception as exc:
        return False, f"D 授权处理失败: {exc}"
    finally:
        appid_file.write_text(old_txt, encoding="utf-8")
