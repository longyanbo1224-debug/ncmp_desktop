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

import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Optional

from app.version import GITHUB_REPO

#: Release 里桌面端安装包的固定文件名（见 .github/workflows/release.yml）
DESKTOP_ASSET_NAME = "ncmp.desktop.zip"
#: 安装包里可执行文件的名字（PyInstaller spec 里的 name）
EXE_NAME = "ncmp desktop.exe"
#: 安装脚本写下的结果文件（放在 %TEMP%），下一次启动时读它告诉用户换没换成
RESULT_NAME = "ncmp-update-result.json"
#: 结果文件多久算过期：换版本到重启一般几秒，超过 10 分钟的记录不再展示
_RESULT_TTL = 600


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


def validate_package(zip_path: str) -> bool:
    """安装包里得真的有 ``ncmp desktop.exe`` 才算数。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
    except Exception:
        return False
    exe = EXE_NAME.lower()
    return any(os.path.basename(n).lower() == exe for n in names)


# PowerShell 替换脚本。占位符 __PID__ / __ZIP__ / __DIR__ / __VERSION__ 由
# build_install_script 填。
_PS_SCRIPT = r"""
$ErrorActionPreference = 'Continue'
$AppPid = __PID__
$ZipPath = '__ZIP__'
$InstallDir = '__DIR__'
$Version = '__VERSION__'
$ResultPath = Join-Path $env:TEMP 'ncmp-update-result.json'
$LogPath = Join-Path $env:TEMP 'ncmp-update.log'

function Write-Log([string]$Message) {
    try {
        Add-Content -Path $LogPath -Encoding UTF8 -Value (
            (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $Message)
    } catch { }
}

function Write-Result([bool]$Ok, [string]$ErrorText) {
    try {
        $payload = @{ ok = $Ok; version = $Version; error = $ErrorText;
                      at = (Get-Date).ToString('o') }
        Set-Content -Path $ResultPath -Encoding UTF8 -Value (
            $payload | ConvertTo-Json -Compress)
    } catch { }
}

function Start-App([string]$Path) {
    try {
        Start-Process -FilePath $Path -WorkingDirectory (Split-Path -Parent $Path)
    } catch {
        Write-Log ('launch failed: ' + $_.Exception.Message)
    }
}

# 脚本自己的当前目录不能留在安装目录里：Windows 不允许重命名一个进程的当前
# 工作目录。旧版就是在这里失败，然后继续把新版塞进旧目录、又启动回旧 exe，
# 用户看到的就是「下载完了、重启了，版本却没变」。
# Set-Location 只改 PowerShell 的位置，改不了进程的当前目录，两个都要设。
Set-Location -Path $env:TEMP
try { [Environment]::CurrentDirectory = $env:TEMP } catch { }

# 等旧进程退出（最多约 120 秒）
for ($i = 0; $i -lt 240; $i++) {
    if (-not (Get-Process -Id $AppPid -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 500
}
Start-Sleep -Milliseconds 600

$parent = Split-Path -Parent $InstallDir
$leaf = Split-Path -Leaf $InstallDir
$old = Join-Path $parent ($leaf + '.old')
$exe = Join-Path $InstallDir 'ncmp desktop.exe'

$tmp = Join-Path $env:TEMP ('ncmp-update-' + [guid]::NewGuid().ToString('N'))

try {
    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    Expand-Archive -Path $ZipPath -DestinationPath $tmp -Force
    $found = Get-ChildItem -Path $tmp -Recurse -Filter 'ncmp desktop.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $found) { throw '安装包里没有 ncmp desktop.exe' }
    $newDir = $found.Directory.FullName

    if (Test-Path $old) { Remove-Item -Recurse -Force $old -ErrorAction SilentlyContinue }

    # 旧目录可能还被占用几秒，改名重试几次；仍然失败就放弃，绝不把新版塞进旧目录
    $renamed = $false
    for ($i = 0; $i -lt 60; $i++) {
        try {
            Rename-Item -Path $InstallDir -NewName ($leaf + '.old') -ErrorAction Stop
            $renamed = $true
            break
        }
        catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $renamed) { throw '旧目录仍被占用，无法替换（可能还有 ncmp desktop 在运行）' }

    Move-Item -Path $newDir -Destination $InstallDir -Force -ErrorAction Stop
    if (-not (Test-Path $exe)) { throw '替换后找不到 ncmp desktop.exe' }

    Write-Log ('updated to ' + $Version)
    Write-Result $true ''
    Start-App $exe

    Start-Sleep -Milliseconds 800
    Remove-Item -Recurse -Force $old -ErrorAction SilentlyContinue
}
catch {
    $message = $_.Exception.Message
    Write-Log ('update failed: ' + $message)
    Write-Result $false $message
    # 已经改名但没换成功：把旧目录改回去，别让用户看着一个空目录
    if (-not (Test-Path $InstallDir) -and (Test-Path $old)) {
        try { Rename-Item -Path $old -NewName $leaf -ErrorAction Stop } catch { }
    }
    # 把旧版拉起来，至少还能接着用
    if (Test-Path $exe) { Start-App $exe }
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
"""


def _ps_quote(path: str) -> str:
    """PowerShell 单引号字符串里，单引号要写成两个。"""
    return str(path).replace("'", "''")


def build_install_script(pid: int, zip_path: str, install_dir_path: str,
                         version: str = "") -> str:
    """生成替换用的 PowerShell 脚本正文。"""
    return (_PS_SCRIPT
            .replace("__PID__", str(int(pid)))
            .replace("__ZIP__", _ps_quote(zip_path))
            .replace("__DIR__", _ps_quote(install_dir_path))
            .replace("__VERSION__", _ps_quote(version)))


def launch_installer(zip_path: str, install_dir_path: str | None = None,
                     pid: int | None = None, version: str = "") -> bool:
    """写好安装脚本并后台拉起。返回是否成功启动（不代表替换一定成功）。"""
    if sys.platform != "win32":
        return False
    install = install_dir_path or install_dir()
    script = build_install_script(pid if pid is not None else os.getpid(),
                                  zip_path, install, version)
    try:
        fd, script_path = tempfile.mkstemp(prefix="ncmp-update-", suffix=".ps1")
        with os.fdopen(fd, "w", encoding="utf-8-sig") as fp:
            fp.write(script)
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags |= subprocess.DETACHED_PROCESS
        # 工作目录必须是 TEMP：继承安装目录会让脚本连自己都替换不了（见脚本开头）
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", script_path],
            cwd=tempfile.gettempdir(),
            creationflags=flags, close_fds=True,
        )
        return True
    except Exception:
        return False
