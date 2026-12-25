"""桌面端自更新安装：下载新版安装包 → 外部脚本替换旧目录 → 重启。

**只在用户明确点了「下载并安装」时才走这条路**，不是静默自动更新：
这个 exe 没有代码签名（见 ``app/update_check.py``），每次替换都要用户点头。

Windows 不允许覆盖正在运行的 exe，所以分三步：
    1. 把 ``ncmp.desktop.zip`` 解压到临时目录，找到里面的 ``ncmp desktop.exe``；
    2. 起一个 PowerShell 脚本：等本进程退出 → 旧目录改名 → 新目录挪进原位
       → 启动新 exe → 删旧目录；
    3. 本进程退出，交给脚本收尾。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import zipfile

from app.version import GITHUB_REPO

#: Release 里桌面端安装包的固定文件名（见 .github/workflows/release.yml）
DESKTOP_ASSET_NAME = "ncmp.desktop.zip"
#: 安装包里可执行文件的名字（PyInstaller spec 里的 name）
EXE_NAME = "ncmp desktop.exe"


def desktop_asset_url(tag: str) -> str:
    """某个 tag 对应的桌面端安装包下载地址。"""
    tag = str(tag or "").strip()
    return (f"https://github.com/{GITHUB_REPO}/releases/download/"
            f"{tag}/{DESKTOP_ASSET_NAME}")


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打出的 exe 里（只有 exe 版才谈得上自更新）。"""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> str:
    """当前安装目录（exe 所在目录）。"""
    return os.path.dirname(os.path.abspath(sys.executable))


def validate_package(zip_path: str) -> bool:
    """安装包里得真的有 ``ncmp desktop.exe`` 才算数。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
    except Exception:
        return False
    exe = EXE_NAME.lower()
    return any(os.path.basename(n).lower() == exe for n in names)


# PowerShell 替换脚本。占位符 __PID__ / __ZIP__ / __DIR__ 由 build_install_script 填。
_PS_SCRIPT = r"""
$ErrorActionPreference = 'Continue'
$AppPid = __PID__
$ZipPath = '__ZIP__'
$InstallDir = '__DIR__'

# 等旧进程退出（最多约 120 秒）
for ($i = 0; $i -lt 240; $i++) {
    if (-not (Get-Process -Id $AppPid -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 500
}
Start-Sleep -Milliseconds 600

$parent = Split-Path -Parent $InstallDir
$leaf = Split-Path -Leaf $InstallDir
$old = Join-Path $parent ($leaf + '.old')

$tmp = Join-Path $env:TEMP ('ncmp-update-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp -Force | Out-Null

try {
    Expand-Archive -Path $ZipPath -DestinationPath $tmp -Force
    $found = Get-ChildItem -Path $tmp -Recurse -Filter 'ncmp desktop.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $found) { throw 'install package has no ncmp desktop.exe' }
    $newDir = $found.Directory.FullName

    if (Test-Path $old) { Remove-Item -Recurse -Force $old -ErrorAction SilentlyContinue }

    # 旧目录可能还被占用几秒，改名重试几次
    for ($i = 0; $i -lt 20; $i++) {
        try { Rename-Item -Path $InstallDir -NewName ($leaf + '.old') -ErrorAction Stop; break }
        catch { Start-Sleep -Milliseconds 500 }
    }
    Move-Item -Path $newDir -Destination $InstallDir -Force

    Start-Process -FilePath (Join-Path $InstallDir 'ncmp desktop.exe')

    Start-Sleep -Milliseconds 800
    Remove-Item -Recurse -Force $old -ErrorAction SilentlyContinue
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
"""


def _ps_quote(path: str) -> str:
    """PowerShell 单引号字符串里，单引号要写成两个。"""
    return str(path).replace("'", "''")


def build_install_script(pid: int, zip_path: str, install_dir_path: str) -> str:
    """生成替换用的 PowerShell 脚本正文。"""
    return (_PS_SCRIPT
            .replace("__PID__", str(int(pid)))
            .replace("__ZIP__", _ps_quote(zip_path))
            .replace("__DIR__", _ps_quote(install_dir_path)))


def launch_installer(zip_path: str, install_dir_path: str | None = None,
                     pid: int | None = None) -> bool:
    """写好安装脚本并后台拉起。返回是否成功启动（不代表替换一定成功）。"""
    if sys.platform != "win32":
        return False
    install = install_dir_path or install_dir()
    script = build_install_script(pid if pid is not None else os.getpid(),
                                 zip_path, install)
    try:
        fd, script_path = tempfile.mkstemp(prefix="ncmp-update-", suffix=".ps1")
        with os.fdopen(fd, "w", encoding="utf-8-sig") as fp:
            fp.write(script)
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags |= subprocess.DETACHED_PROCESS
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", script_path],
            creationflags=flags, close_fds=True,
        )
        return True
    except Exception:
        return False
