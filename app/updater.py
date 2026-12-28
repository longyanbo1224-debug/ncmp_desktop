"""桌面端更新安装：测速选最快节点下载安装程序（Inno Setup），打开交互式向导。

**程序不自己替换文件**：点了「下载安装程序」先并发测速各下载节点，选最快的
把 ``ncmp-setup.exe`` 下到用户的「下载」目录，下载完成后自动打开安装向导并
退出旧程序（含托盘后台）；替换文件这一步由用户在向导里点「下一步」亲自完成，
不做静默安装。

安装程序由 Inno Setup 生成（脚本见 ``installer/ncmp.iss``）：
    1. 并发测速各镜像与 GitHub 直连，按实测速度排序选最快节点（失败自动换下一个）；
    2. 把安装程序下到系统「下载」目录（与浏览器默认下载位置一致）；
    3. 下载完成后校验文件，拉起安装程序向导，再退出旧程序（含托盘）；
    4. 用户在向导里点「下一步」完成升级，向导结束时可选择启动新版。

便携版 ``ncmp.desktop.zip`` 不走本模块，始终由用户手动解压并复制到目录替换。

v1.2.9 初版和 v1.3.0 初版的一键更新还是「下载 zip + PowerShell 脚本替换」，
由那两个版本自己的代码决定，仍会去 release 下载 ``ncmp.desktop.zip``，
所以 release 里除了 ``ncmp-setup.exe`` 也继续发布这个 zip（便携版手动解压替换）。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import requests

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
#: github.akams.cn 的 ?url= 入口只返回落地页、不下发文件，不能用于程序内下载。
#: 各节点速度随时波动，下载前会并发实测并选最快的，这里只提供候选池和兜底顺序。
DOWNLOAD_MIRRORS = (
    "https://gh-proxy.com",
    "https://gh-proxy.org",
    "https://gh.catmak.name",
    "https://ghproxy.net",
)
#: 测速时每个节点抓取的字节数（够分辨快慢，又不会真把安装包拉下来）
_PROBE_BYTES = 1 << 17
_PROBE_TIMEOUT = (3, 4)
_PROBE_MAX_SECONDS = 5.0
#: 并发测速的整体上限，超时直接用已拿到的结果，别让用户干等
_RANK_MAX_SECONDS = 8.0


def setup_asset_url(tag: str) -> str:
    """某个 tag 对应的桌面端安装程序原始下载地址（github.com）。"""
    tag = str(tag or "").strip()
    return (f"https://github.com/{GITHUB_REPO}/releases/download/"
            f"{tag}/{SETUP_ASSET_NAME}")


def setup_download_urls(tag: str) -> list[str]:
    """安装程序的候选下载地址：国内镜像优先，GitHub 直连兜底。

    实际下载前还会用 :func:`rank_urls` 并发测速，按实测速度重新排序。
    """
    direct = setup_asset_url(tag)
    return [f"{mirror.rstrip('/')}/{direct}" for mirror in DOWNLOAD_MIRRORS] + [direct]


def probe_speed(url: str) -> float | None:
    """测一个候选地址的下载速度（字节/秒）；不是有效安装包则返回 ``None``。"""
    try:
        t0 = time.monotonic()
        with requests.get(
                url, stream=True,
                headers={"Range": f"bytes=0-{_PROBE_BYTES - 1}",
                         "User-Agent": "ncmp-desktop"},
                timeout=_PROBE_TIMEOUT) as resp:
            if resp.status_code not in (200, 206):
                return None
            if "text/html" in (resp.headers.get("Content-Type") or "").lower():
                return None
            got = 0
            first = True
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                if first:
                    first = False
                    if not chunk.startswith(b"MZ"):
                        return None
                got += len(chunk)
                if got >= _PROBE_BYTES or time.monotonic() - t0 > _PROBE_MAX_SECONDS:
                    break
        elapsed = time.monotonic() - t0
        if got < 1024 or elapsed > _PROBE_MAX_SECONDS:
            return None
        return got / max(0.05, elapsed)
    except Exception:
        return None


def rank_urls(urls) -> list[str]:
    """并发测速候选地址，按实测速度从快到慢排序；测不出来的排在后面兜底。"""
    candidates = list(dict.fromkeys(urls))
    if len(candidates) <= 1:
        return candidates
    pool = ThreadPoolExecutor(max_workers=min(8, len(candidates)))
    futures = {u: pool.submit(probe_speed, u) for u in candidates}
    done, _ = wait(futures.values(), timeout=_RANK_MAX_SECONDS)
    speeds = [futures[u].result() if futures[u] in done else None for u in candidates]
    pool.shutdown(wait=False, cancel_futures=True)
    measured = [(u, s) for u, s in zip(candidates, speeds) if s]
    if not measured:
        return candidates
    measured.sort(key=lambda item: item[1], reverse=True)
    return [u for u, _ in measured] + [u for u, s in zip(candidates, speeds) if not s]


def rank_download_urls(tag: str) -> list[str]:
    """某个 tag 的安装程序候选地址，按实测速度从快到慢排序。"""
    return rank_urls(setup_download_urls(tag))


def downloads_dir() -> str:
    """用户「下载」目录：优先取系统已知文件夹，取不到退回 ~/Downloads。"""
    try:
        from PySide6.QtCore import QStandardPaths
        path = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        if path:
            return str(Path(path))
    except Exception:
        pass
    return str(Path.home() / "Downloads")


def setup_download_path() -> str:
    """安装程序的保存路径（用户「下载」目录，与浏览器下载位置一致）。"""
    directory = Path(downloads_dir())
    directory.mkdir(parents=True, exist_ok=True)
    return str(directory / SETUP_ASSET_NAME)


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
    """以交互方式打开安装程序（不加静默参数），由用户在向导里点「下一步」。

    返回值只代表是否成功启动；文件替换仍由用户亲自操作。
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
