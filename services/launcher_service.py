import shutil
import subprocess
from pathlib import Path
from typing import Tuple

from config import BIN_DIR, config


def configure_and_launch_480(appid: str, exe_path: str) -> Tuple[bool, str]:
    """为指定游戏配置 480 联机环境（注入 overlayinjector / steam_api / steam_appid.txt）并启动。"""
    exe = Path(exe_path)
    if not exe.is_file():
        return False, f"找不到游戏 EXE 文件: {exe_path}"

    game_dir = exe.parent
    required = ["overlayinjector.exe", "steam_api.dll"]
    missing = [f for f in required if not (BIN_DIR / f).is_file()]
    if missing:
        return False, f"工具箱 bin 目录缺少组件: {', '.join(missing)}"

    for fname in required:
        shutil.copy2(BIN_DIR / fname, game_dir / fname)

    # 写入 480 AppID
    (game_dir / "steam_appid.txt").write_text("480", encoding="utf-8")

    # 记录配置
    mapping = config.data.setdefault("online_games_480", {})
    mapping[str(appid)] = str(exe)
    config.save()

    try:
        injector = game_dir / "overlayinjector.exe"
        if injector.is_file():
            subprocess.Popen([str(injector), str(exe)], cwd=str(game_dir))
        else:
            subprocess.Popen([str(exe)], cwd=str(game_dir))
        return True, f"已配置 480 联机并启动：{exe.name}"
    except Exception as exc:
        return False, f"启动失败: {exc}"
