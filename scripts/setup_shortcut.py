#!/usr/bin/env python3
"""在 Windows 桌面创建“驾考答题助手”快捷方式（.lnk）。

用法（在项目根目录执行）：
  python scripts/setup_shortcut.py
  python scripts/setup_shortcut.py --python "D:\\Python\\pythonw.exe"
  python scripts/setup_shortcut.py --lnk "C:\\temp\\test.lnk"   # 自定义输出位置（测试用）

说明：使用纯 ctypes 调用 Windows COM（IShellLinkW + IPersistFile），不依赖 pywin32。
运行时需要带 tkinter 的 Python（pythonw.exe）；脚本会自动尝试从当前解释器 / 常见路径寻找。
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import glob
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
GUI_PY = PROJECT_DIR / "gui.py"


class GUID(ctypes.Structure):
    _fields_ = [("Data", ctypes.c_ubyte * 16)]


def _guid(s: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


def _method(ptr, index: int, restype, argtypes, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(ptr, *args)


def create_lnk(lnk_path: Path, target: str, arguments: str, workdir: str, description: str) -> None:
    if os.name != "nt":
        raise OSError("此脚本仅支持 Windows")
    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    ptr = ctypes.c_void_p()
    try:
        clsid = _guid("00021401-0000-0000-C000-000000000046")  # CLSID_ShellLink
        iid = _guid("000214F9-0000-0000-C000-000000000046")     # IID_IShellLinkW
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(ptr))
        if hr != 0:
            raise OSError(f"CoCreateInstance 失败：0x{hr & 0xffffffff:08x}")
        _method(ptr, 20, ctypes.c_long, [wt.LPCWSTR], target)               # IShellLinkW::SetPath
        _method(ptr, 11, ctypes.c_long, [wt.LPCWSTR], arguments)            # SetArguments
        _method(ptr, 7, ctypes.c_long, [wt.LPCWSTR], description)          # SetDescription
        _method(ptr, 9, ctypes.c_long, [wt.LPCWSTR], workdir)               # SetWorkingDirectory
        iid_pf = _guid("0000010b-0000-0000-C000-000000000046")              # IID_IPersistFile
        pf = ctypes.c_void_p()
        hr = _method(ptr, 0, ctypes.c_long, [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                     ctypes.byref(iid_pf), ctypes.byref(pf))
        if hr != 0:
            raise OSError(f"QueryInterface(IPersistFile) 失败：0x{hr & 0xffffffff:08x}")
        try:
            hr = _method(pf, 6, ctypes.c_long, [wt.LPCWSTR, ctypes.c_int], str(lnk_path), 1)  # Save
            if hr != 0:
                raise OSError(f"保存快捷方式失败：0x{hr & 0xffffffff:08x}")
            _method(pf, 2, ctypes.c_ulong, [])
        finally:
            _method(ptr, 2, ctypes.c_ulong, [])
    finally:
        ole32.CoUninitialize()


def _has_tkinter(pythonw: Path) -> bool:
    """检查 Python 是否带 tkinter（优先用同目录 python.exe 检测，避免 pythonw 无输出）。"""
    try:
        exe = pythonw.with_name("python.exe")
        if not exe.exists():
            exe = pythonw
        r = subprocess.run(
            [str(exe), "-c", "import tkinter"],
            capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0
    except Exception:
        return False


def _pythonw_candidates(explicit: str | None) -> list[Path]:
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    here = Path(sys.executable)
    cands += [
        here.with_name("pythonw.exe"),
        here,
    ]
    for name in ("pythonw.exe", "pythonw"):
        found = shutil.which(name)
        if found:
            cands.append(Path(found))
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python"
    for pattern in (str(local / "Python3*" / "pythonw.exe"), r"C:\Python3*\pythonw.exe"):
        cands += [Path(p) for p in glob.glob(pattern)]
    out, seen = [], set()
    for p in cands:
        key = str(p).lower()
        if key in seen or not p.exists() or not p.name.lower().startswith("pythonw"):
            continue
        seen.add(key)
        out.append(p)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="创建桌面快捷方式")
    ap.add_argument("--python", default="", help="pythonw.exe 完整路径（默认自动寻找）")
    ap.add_argument("--lnk", default="", help="快捷方式输出路径（默认桌面）")
    ap.add_argument("--name", default="驾考答题助手.lnk", help="快捷方式文件名")
    args = ap.parse_args()

    if not GUI_PY.exists():
        print(f"找不到 {GUI_PY}", file=sys.stderr)
        return 2
    cands = _pythonw_candidates(args.python or None)
    if not cands:
        print("找不到 pythonw.exe，请用 --python 指定带 tkinter 的 Python 路径", file=sys.stderr)
        return 2
    py = next((p for p in cands if _has_tkinter(p)), None)
    if py is None:
        print(f"找到 {cands[0]}，但它似乎缺少 tkinter；请用 --python 指定带 tkinter 的 pythonw.exe", file=sys.stderr)
        return 2
    if args.lnk:
        lnk = Path(args.lnk).resolve()
        lnk.parent.mkdir(parents=True, exist_ok=True)
    else:
        desktop = Path(os.path.join(os.environ.get("USERPROFILE", str(Path.home())), "Desktop"))
        lnk = desktop / args.name
    create_lnk(lnk, str(py), f'"{GUI_PY}"', str(PROJECT_DIR), "驾考答题助手 - 一键识题作答")
    print(f"快捷方式已创建：{lnk}")
    print(f"目标：{py} \"{GUI_PY}\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
