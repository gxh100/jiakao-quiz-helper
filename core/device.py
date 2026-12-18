"""通过 adb 截取手机屏幕与模拟点击。"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class DeviceError(RuntimeError):
    pass


class Device:
    def __init__(self, adb: str, serial: str):
        self.adb = adb
        self.serial = serial

    def _run(self, *args: str, binary: bool = False, timeout: int = 25):
        cmd = [self.adb, "-s", self.serial, *args]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
        except FileNotFoundError as exc:
            raise DeviceError(f"找不到 adb：{self.adb}") from exc
        except subprocess.TimeoutExpired as exc:
            raise DeviceError("adb 命令超时，请检查手机连接后重试。") from exc
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", "replace").strip()
            raise DeviceError(f"adb 执行失败：{err or '未知错误'}")
        if binary:
            return r.stdout
        return (r.stdout or b"").decode("utf-8", "replace")

    def capture(self, path: Path) -> Path:
        """把手机当前画面保存为 PNG。"""
        data = self._run("exec-out", "screencap", "-p", binary=True)
        if data.startswith(b"\x89PNG"):
            path.write_bytes(data)
            return path
        # 个别机型 exec-out 取不到 PNG，退回先存手机再 pull 的方式
        self._run("shell", "screencap", "-p", "/sdcard/quiz_shot.png")
        self._run("pull", "/sdcard/quiz_shot.png", str(path))
        if not path.exists() or not path.read_bytes().startswith(b"\x89PNG"):
            raise DeviceError("截屏失败：没有拿到有效的 PNG 画面。")
        return path

    def tap(self, x: float, y: float) -> None:
        self._run("shell", "input", "tap", str(int(round(x))), str(int(round(y))))

    def swipe(self, x1: float, y1: float, x2: float, y2: float, ms: int = 250) -> None:
        self._run(
            "shell", "input", "swipe",
            str(int(round(x1))), str(int(round(y1))),
            str(int(round(x2))), str(int(round(y2))),
            str(int(ms)),
        )
