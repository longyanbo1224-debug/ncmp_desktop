"""桌面端更新安装：下载新版安装程序（Inno Setup），交给用户手动安装。

**程序不自己替换文件**：点了「下载安装程序」只负责把 ``ncmp-setup.exe``
下载到本地并告诉用户保存位置，不自动运行、不退出、不替换任何文件；
是否安装、何时安装完全由用户双击安装程序、在向导里点「下一步」决定。

安装程序由 Inno Setup 生成（脚本见 ``installer/ncmp.iss``）：
    1. 把安装程序下到 ``%TEMP%\\ncmp-setup.exe``；
    2. 下载完成后弹窗提示路径，可打开所在文件夹；
    3. 用户手动双击运行安装向导完成升级，向导结束时可选择启动新版。

便携版 ``ncmp.desktop.zip`` 不走本模块，始终由用户手动解压并复制到目录替换。

v1.2.9 初版和 v1.3.0 初版的一键更新还是「下载 zip + PowerShell 脚本替换」，
由那两个版本自己的代码决定，仍会去 release 下载 ``ncmp.desktop.zip``，
所以 release 里除了 ``ncmp-setup.exe`` 也继续发布这个 zip（便携版手动解压替换）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

from app.version import GITHUB_REPO

#: Release 里 Inno Setup 安装程序的文件名（见 .github/workflows/release.yml）
SETUP_ASSET_NAME = "ncmp-setup.exe"
#: 旧的便携包文件名：老版本的更新流程和手动下载仍用它
DESKTOP_ASSET_NAME = "ncmp.desktop.zip"
#: 安装包里可执行文件的名字（PyInstaller spec 里的 name）
EXE_NAME = "ncmp desktop.exe"
#: 小于这个大小的 ncmp-setup.exe 肯定是下载失败/错误页
_MIN_SETUP_BYTES = 1 << 20
#: GitHub 下载加速镜像（路径式：镜像域名 + 完整 github.com 下载地址）。
#: github.akams.cn 的 ?url= 入口只返回落地页、不下发文件，不能用于程序内下载；
#: 实测 ghproxy.net 会正常返回安装程序的二进制内容。
DOWNLOAD_MIRRORS = ("https://ghproxy.net",)


def setup_asset_url(tag: str) -> str:
    """某个 tag 对应的桌面端安装程序原始下载地址（github.com）。"""
    tag = str(tag or "").strip()
    return (f"https://github.com/{GITHUB_REPO}/releases/download/"
            f"{tag}/{SETUP_ASSET_NAME}")


def setup_download_urls(tag: str) -> list[str]:
    """安装程序的候选下载地址：国内镜像优先，GitHub 直连兜底。

    国内直连 github.com 常出现 connect timeout；下载器逐个尝试，取第一个
    返回完整 PE 安装包的地址。
    """
    direct = setup_asset_url(tag)
    return [f"{mirror.rstrip('/')}/{direct}" for mirror in DOWNLOAD_MIRRORS] + [direct]


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打出的 exe 里（只有 exe 版才谈得上自更新）。"""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> str:
    """当前安装目录（exe 所在目录）。"""
    return os.path.dirname(os.path.abspath(sys.executable))


def validate_setup(path: str) -> bool:
    """下载下来的是不是一个像样的 Windows 安装程序（PE 头 + 体积够大）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fp:
            head = fp.read(2)
    except OSError:
        return False
    return size >= _MIN_SETUP_BYTES and head == b"MZ"


def launch_installer(setup_path: str) -> bool:
    """辅助函数：以交互方式打开安装程序（不加静默参数）。

    应用内更新流程目前**不自动调用**它——只下载并提示用户手动双击运行。
    返回值只代表是否成功启动。
    """
    if sys.platform != "win32":
        return False
    try:
        flags = 0
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags |= subprocess.DETACHED_PROCESS
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        # 工作目录给临时目录，别让安装程序继承安装目录
        subprocess.Popen(
            [setup_path],
            cwd=tempfile.gettempdir(),
            creationflags=flags, close_fds=True,
        )
        return True
    except Exception:
        return False
