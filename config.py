import json
import os
import shutil
import sys
import winreg
from pathlib import Path
from typing import Any, Dict


def get_app_dir() -> Path:
    """获取程序安装/运行根目录，确保所有默认配置与安装目录在一起。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = get_app_dir()
_RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
BIN_DIR = APP_DIR / "bin" if (APP_DIR / "bin").is_dir() else (_RES_DIR / "bin")
ASSETS_DIR = APP_DIR / "assets" if (APP_DIR / "assets").is_dir() else (_RES_DIR / "assets")
DEFAULT_DATA_DIR = APP_DIR / "data"
DEFAULT_KEYS_DIR = DEFAULT_DATA_DIR / "keys"
DEFAULT_CACHE_DIR = DEFAULT_DATA_DIR / "cache"
IMAGE_CACHE_DIR = DEFAULT_CACHE_DIR / "images"
WALLPAPER_CACHE_DIR = DEFAULT_CACHE_DIR / "wallpapers"
TRAINER_DIR = DEFAULT_DATA_DIR / "trainers"
CONFIG_FILE = DEFAULT_DATA_DIR / "config.json"


def detect_steam_path() -> str:
    """从 Windows 注册表自动检测 Steam 安装路径。"""
    candidates = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]
    for root, subkey, value_name in candidates:
        try:
            with winreg.OpenKey(root, subkey) as key:
                val, _ = winreg.QueryValueEx(key, value_name)
                if val and os.path.isdir(val):
                    return os.path.normpath(val)
        except OSError:
            continue
    return ""


DEFAULT_RESOURCES = [
    {"name": "Steam 商店", "url": "https://store.steampowered.com", "category": "Steam", "color": "#3B82F6"},
    {"name": "Steam 社区", "url": "https://steamcommunity.com", "category": "Steam", "color": "#2563EB"},
    {"name": "SteamDB", "url": "https://steamdb.info", "category": "工具", "color": "#10B981"},
    {"name": "SteamTools", "url": "https://www.steamtools.net", "category": "工具", "color": "#8B5CF6"},
    {"name": "CS.RIN.RU", "url": "https://cs.rin.ru/forum/", "category": "游戏", "color": "#EF4444"},
    {"name": "FLiNG 修改器", "url": "https://flingtrainer.com", "category": "工具", "color": "#A855F7"},
    {"name": "ManifestHub", "url": "https://manifesthub1.filegear-sg.me/", "category": "清单", "color": "#06B6D4"},
    {"name": "Online-Fix 联机", "url": "https://online-fix.me", "category": "联机", "color": "#F59E0B"},
]


class ConfigManager:
    """全局配置管理器：默认将所有配置、密钥、缓存保存在程序安装目录下，支持自定义路径。"""

    def __init__(self) -> None:
        self._ensure_dirs()
        self.data: Dict[str, Any] = self._load()
        self._migrate_initial_keys()

    def _migrate_initial_keys(self) -> None:
        """若安装目录 keys 为空，自动从常见本地目录迁移已有密钥到安装目录。"""
        target_dir = self.keys_dir
        if (target_dir / "depotkeys.json").is_file():
            return
        candidates = [
            Path(r"C:\Users\lixia\Downloads\steam入库\KYE"),
        ]
        for src_dir in candidates:
            if (src_dir / "depotkeys.json").is_file():
                for fname in ("depotkeys.json", "appaccesstokens.json"):
                    src = src_dir / fname
                    if src.is_file():
                        try:
                            shutil.copy2(src, target_dir / fname)
                        except Exception:
                            pass
                break

    def _ensure_dirs(self) -> None:
        for d in (
            DEFAULT_DATA_DIR,
            DEFAULT_KEYS_DIR,
            DEFAULT_CACHE_DIR,
            IMAGE_CACHE_DIR,
            WALLPAPER_CACHE_DIR,
            TRAINER_DIR,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def _default_config(self) -> Dict[str, Any]:
        return {
            "steam_path": detect_steam_path(),
            "keys_dir": str(DEFAULT_KEYS_DIR),
            "trainer_dir": str(TRAINER_DIR),
            "manifesthub_api_key": "",
            "wallpaper_path": "",
            "wallpaper_opacity": 0.14,
            "online_games_480": {},  # appid -> exe_path
            "custom_resources": [],
            "hidden_default_resources": [],
        }

    def _load(self) -> Dict[str, Any]:
        cfg = self._default_config()
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception:
                pass
        # 确保 keys_dir 存在
        keys_dir = cfg.get("keys_dir") or str(DEFAULT_KEYS_DIR)
        try:
            Path(keys_dir).mkdir(parents=True, exist_ok=True)
        except Exception:
            cfg["keys_dir"] = str(DEFAULT_KEYS_DIR)
        return cfg

    def save(self) -> None:
        DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    @property
    def steam_path(self) -> str:
        return self.data.get("steam_path", "")

    @steam_path.setter
    def steam_path(self, value: str) -> None:
        self.data["steam_path"] = os.path.normpath(value) if value else ""
        self.save()

    @property
    def keys_dir(self) -> Path:
        p = Path(self.data.get("keys_dir") or str(DEFAULT_KEYS_DIR))
        p.mkdir(parents=True, exist_ok=True)
        return p

    @keys_dir.setter
    def keys_dir(self, value: str) -> None:
        p = Path(value) if value else DEFAULT_KEYS_DIR
        p.mkdir(parents=True, exist_ok=True)
        self.data["keys_dir"] = str(p)
        self.save()

    @property
    def trainer_dir(self) -> Path:
        p = Path(self.data.get("trainer_dir") or str(TRAINER_DIR))
        p.mkdir(parents=True, exist_ok=True)
        return p

    @trainer_dir.setter
    def trainer_dir(self, value: str) -> None:
        p = Path(value) if value else TRAINER_DIR
        p.mkdir(parents=True, exist_ok=True)
        self.data["trainer_dir"] = str(p)
        self.save()


config = ConfigManager()
