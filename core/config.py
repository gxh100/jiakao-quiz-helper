"""配置读写、adb 与手机序列号解析。"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "config.json"

DEFAULT_CONFIG = {
    "adb_path": "",
    "device_serial": "",
    "bank_file": "data/bank.jsonl",
    "records_dir": "records",
    "winocr_ps1": "tools/winocr.ps1",
    "keep_live_shots": 40,
    "auto_answer_image": True,
    "online": {
        "enabled": True,
        "providers": ["bing", "duckduckgo", "searxng"],
        "searxng_url": "",
        "timeout": 10,
        "max_results": 5,
        "auto_click": False,
        "ai": {
            "enabled": True,
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key_env": "QUIZ_AI_API_KEY",
            "api_key": "",
            "timeout": 30,
            "temperature": 0,
        },
    },
}


class ConfigError(RuntimeError):
    pass


def _merge(base: dict, override: dict) -> dict:
    """递归合并配置：字典逐层合并，列表和标量直接覆盖。"""
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            user = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ConfigError(f"config.json 格式错误：{exc}") from exc
        if isinstance(user, dict):
            cfg = _merge(cfg, user)
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_path(value: str | Path) -> Path:
    p = Path(value)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p


def find_adb(cfg: dict) -> str:
    candidates = [
        cfg.get("adb_path") or "",
        os.environ.get("ADB_PATH", ""),
        str(BASE_DIR / "tools" / "adb.exe"),
        str(BASE_DIR / "tools" / "platform-tools" / "adb.exe"),
        str(BASE_DIR / "tools" / "scrcpy" / "adb.exe"),
        r"D:\scrcpy\scrcpy-win64-v5.1\adb.exe",
        shutil.which("adb") or "",
        os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise ConfigError(
        "未找到 adb.exe。请安装 scrcpy 或 Android platform-tools，"
        "在 config.json 的 adb_path 中填写 adb.exe 的完整路径，或把 adb 加入 PATH。"
    )


def list_devices(adb: str) -> list[str]:
    try:
        r = subprocess.run(
            [adb, "devices"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except FileNotFoundError as exc:
        raise ConfigError(f"找不到 adb：{adb}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ConfigError("adb devices 超时，请检查手机连接。") from exc
    serials = []
    for line in (r.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def resolve_serial(cfg: dict) -> str:
    adb = find_adb(cfg)
    wanted = str(cfg.get("device_serial") or "").strip()
    serials = list_devices(adb)
    if wanted:
        if serials and wanted not in serials:
            raise ConfigError(
                f"config.json 指定的手机 {wanted} 未连接；当前已连接：{', '.join(serials) or '无'}"
            )
        return wanted
    if not serials:
        raise ConfigError(
            "未检测到已连接的手机。请用数据线连接手机并开启 USB 调试（adb devices 能看到 device 状态）。"
        )
    if len(serials) > 1:
        raise ConfigError(
            f"检测到多台设备（{', '.join(serials)}），请在 config.json 的 device_serial 中指定其中一台。"
        )
    return serials[0]
