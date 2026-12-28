"""桌面端自更新安装：下载新版安装程序（Inno Setup）→ 静默安装 → 重启。

**只在用户明确点了「下载并安装」时才走这条路**，不是静默自动更新：
这个 exe 没有代码签名（见 ``app/update_check.py``），每次替换都要用户点头。

新版安装包是 Inno Setup 生成的 ``ncmp-setup.exe``（脚本见 ``installer/ncmp.iss``）：
    1. 把安装程序下到 ``%TEMP%\\ncmp-setup.exe``；
    2. 以 ``/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS`` 拉起，
       本进程随即退出（安装程序会等旧进程退出或通过 Restart Manager 关掉它）；
    3. 安装程序覆盖安装目录，把结果写进 ``%TEMP%\\ncmp-update-result.json``，
       装完自己拉起新版；新版启动时读结果，成功弹提示、失败弹原因。

v1.2.9 初版和 v1.3.0 的一键更新还是「下载 zip + PowerShell 脚本替换」，
由那两个版本自己的代码决定，仍会去 release 下载 ``ncmp.desktop.zip``，
所以 release 里除了 ``ncmp-setup.exe`` 也继续发布这个 zip。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Optional

from app.version import GITHUB_REPO

#: Release 里 Inno Setup 安装程序的文件名（见 .github/workflows/release.yml）
SETUP_ASSET_NAME = "ncmp-setup.exe"
#: 旧的便携包文件名：老版本的更新流程和手动下载仍用它
DESKTOP_ASSET_NAME = "ncmp.desktop.zip"
#: 安装包里可执行文件的名字（PyInstaller spec 里的 name）
EXE_NAME = "ncmp desktop.exe"
#: 安装程序写下的结果文件（放在 %TEMP%），启动时读一次
RESULT_NAME = "ncmp-update-result.json"
#: 结果文件多久算过期：换版本到重启一般几秒，超过 10 分钟的记录不再展示
_RESULT_TTL = 600
#: 小于这个大小的 ncmp-setup.exe 肯定是下载失败/错误页
_MIN_SETUP_BYTES = 1 << 20


def setup_asset_url(tag: str) -> str:
    """某个 tag 对应的桌面端安装程序下载地址。"""
    tag = str(tag or "").strip()
    return (f"https://github.com/{GITHUB_REPO}/releases/download/"
            f"{tag}/{SETUP_ASSET_NAME}")


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打出的 exe 里（只有 exe 版才谈得上自更新）。"""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> str:
    """当前安装目录（exe 所在目录）。"""
    return os.path.dirname(os.path.abspath(sys.executable))


def result_path() -> str:
    """安装结果文件的固定位置（启动时读一次）。"""
    return os.path.join(tempfile.gettempdir(), RESULT_NAME)


def consume_result() -> Optional[dict]:
    """读走安装结果；没有、坏了或过期都返回 None。

    读一次就删，避免每次启动都重复提示。
    """
    path = result_path()
    try:
        if time.time() - os.path.getmtime(path) > _RESULT_TTL:
            os.unlink(path)
            return None
        with open(path, encoding="utf-8-sig") as fp:
            data = json.load(fp)
        os.unlink(path)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def validate_setup(path: str) -> bool:
    """下载下来的是不是一个像样的 Windows 安装程序（PE 头 + 体积够大）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fp:
            head = fp.read(2)
    except OSError:
        return False
    return size >= _MIN_SETUP_BYTES and head == b"MZ"


def installer_args(version: str = "") -> list[str]:
    """静默安装参数：不弹窗、装完不自动重启（由安装脚本自己拉起新版）。"""
    args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            "/CLOSEAPPLICATIONS", "/NCMPUPDATE=1"]
    if version:
        args.append(f"/NCMPVERSION={version}")
    return args


def launch_installer(setup_path: str, version: str = "") -> bool:
    """后台拉起安装程序。返回是否成功启动（不代表安装一定成功）。"""
    if sys.platform != "win32":
        return False
    try:
        flags = 0
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags |= subprocess.DETACHED_PROCESS
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        # 工作目录给临时目录：别让安装程序继承安装目录（旧版 PowerShell 脚本就栽在这）
        subprocess.Popen(
            [setup_path, *installer_args(version)],
            cwd=tempfile.gettempdir(),
            creationflags=flags, close_fds=True,
        )
        return True
    except Exception:
        return False
