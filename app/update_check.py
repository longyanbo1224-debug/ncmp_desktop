"""启动时检查 GitHub Releases 有没有新版本。

**本模块只检查、只提示。** 不静默下载、不静默替换——这个 exe 没有代码签名，
自动替换等于给用户开了一条"可执行文件可被中间人替换"的通道，更新包从哪来、
有没有被篡改，程序自己没法验证。所以替换这一步必须由用户在弹窗里明确点
「下载安装程序」才走：只把 ``ncmp-setup.exe`` 下载到本地并提示用户手动运行
安装向导，程序不自动替换文件（下载逻辑在 ``app/updater.py``）。

频率限制：最多 24 小时查一次，时间戳记在 AppConfig 里，
避免每次启动都去打 GitHub 的接口。**时间戳只在真的连上远端之后才写**——
网络抖动不该把后面 24 小时一起锁死（手动检查会先一步发现这个问题）。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

import requests
from PySide6.QtCore import QThread, Signal

from app.version import (
    API_LATEST_RELEASE,
    RELEASES_LIST_URL,
    RELEASES_URL,
    WEB_LATEST_RELEASE,
    is_newer,
    mirror_url,
)

logger = logging.getLogger(__name__)

_TIMEOUT = 8
_MIN_INTERVAL = timedelta(hours=24)
_LAST_CHECK_KEY = "last_update_check"


class CheckResult(NamedTuple):
    """:attr reachable: 是否连上了远端；连上但没新版时 :attr tag 是当前最新版。"""

    reachable: bool
    tag: str = ""
    url: str = ""
    notes: str = ""


def _should_check() -> bool:
    """距上次检查是否超过 24 小时。读不到配置就当该查。"""
    try:
        from app.app_config import AppConfig
        raw = str(AppConfig().get(_LAST_CHECK_KEY, "") or "")
        if not raw:
            return True
        last = datetime.fromisoformat(raw)
        return datetime.now() - last >= _MIN_INTERVAL
    except Exception:
        return True


def _mark_checked() -> None:
    """记下这次检查的时间。失败静默——不该因为记不上时间就报错。"""
    try:
        from app.app_config import AppConfig
        cfg = AppConfig()
        cfg.set(_LAST_CHECK_KEY, datetime.now().isoformat(timespec="seconds"))
        cfg.save()
    except Exception:
        pass


def _fetch_via_api() -> Optional[CheckResult]:
    """通道 1：GitHub API（JSON）。连上就算 reachable，哪怕已是最新版。"""
    resp = requests.get(
        API_LATEST_RELEASE,
        timeout=_TIMEOUT,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ncmp-desktop",
        },
    )
    if resp.status_code != 200:
        logger.debug("更新检查 API 返回 %s", resp.status_code)
        return None
    data = resp.json()
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return None
    return CheckResult(True, tag, str(data.get("html_url") or RELEASES_URL),
                       str(data.get("body") or ""))


def _fetch_via_web_redirect() -> Optional[CheckResult]:
    """通道 2：releases/latest 的 302 跳转。

    github.com 会把 /releases/latest 重定向到 /releases/tag/vX.Y.Z，
    跟完跳转读最终地址的最后一段就是 tag，不必解析 HTML。
    """
    resp = requests.get(
        WEB_LATEST_RELEASE,
        timeout=_TIMEOUT,
        headers={"User-Agent": "ncmp-desktop"},
        allow_redirects=True,
    )
    if resp.status_code != 200:
        logger.debug("更新检查网页通道返回 %s", resp.status_code)
        return None
    tag = str(resp.url or "").rstrip("/").rsplit("/", 1)[-1].strip()
    # 没跳转（停在 /latest）或跳到别处时取不到像样的 tag，视为此路不通
    if not tag or tag.lower() == "latest" or not tag.lower().startswith("v"):
        return None
    return CheckResult(True, tag, f"{RELEASES_LIST_URL}/tag/{tag}")


_BOLD_ITEM = re.compile(r"^\s*[-*]\s+\*\*(.+?)\*\*")
_PLAIN_ITEM = re.compile(r"^\s*[-*]\s+(.+)")


def _clean(text: str, width: int = 40) -> str:
    text = text.replace("`", "").replace("**", "").strip().rstrip("：:，,。")
    return text if len(text) <= width else text[:width - 1] + "…"


def summarize_notes(body: str, limit: int = 6) -> str:
    """把 release 说明压成弹窗里放得下的简述。

    取第一段正文当概述，再列出各条目的加粗标题（没有加粗就取条目原文），
    最多 ``limit`` 条。说明为空时返回空串。
    """
    lines = (body or "").replace("\r\n", "\n").split("\n")
    intro = ""
    for line in lines:
        text = line.strip()
        if text and not text.startswith(("#", "-", "*", ">", "|")):
            intro = _clean(text, 80)
            break
    items = []
    for pattern in (_BOLD_ITEM, _PLAIN_ITEM):
        for line in lines:
            match = pattern.match(line)
            if match:
                title = _clean(match.group(1))
                if title and title not in items:
                    items.append(title)
        if items:
            break
    shown = ["· " + t for t in items[:limit]]
    if len(items) > limit:
        shown.append(f"……等 {len(items)} 项")
    parts = [p for p in (intro, "\n".join(shown)) if p]
    return "\n\n".join(parts)


def fetch_latest() -> CheckResult:
    """两条通道依次尝试，全都不通返回 ``CheckResult(False)``。"""
    for name, fetch in (("api", _fetch_via_api), ("web", _fetch_via_web_redirect)):
        try:
            result = fetch()
        except Exception as e:
            logger.debug("更新检查通道 %s 失败: %s", name, e)
            continue
        if result is not None:
            return result
    return CheckResult(False)


class UpdateChecker(QThread):
    """后台线程查最新 release。

    :signal checked: (是否有新版本, 远端版本号, 下载页 URL)
    :signal failed: 两个通道都没连上（手动检查时据此提示用户）
    :signal uptodate: 连上了，但已经是最新版（手动检查时据此提示用户）
    :attr notes: 有新版本时的更新简述（只有 API 通道拿得到，网页通道为空）
    """

    checked = Signal(bool, str, str)
    failed = Signal()
    uptodate = Signal()

    def __init__(self, parent=None, force: bool = False) -> None:
        super().__init__(parent)
        self._force = force
        self.notes = ""

    def run(self) -> None:
        if not self._force and not _should_check():
            return
        result = fetch_latest()
        if not result.reachable:
            logger.debug("更新检查：两条通道都没连上")
            # 没连上就不写时间戳，否则一次抖动会锁死 24 小时
            self.failed.emit()
            return
        _mark_checked()
        if is_newer(result.tag):
            logger.info("发现新版本 %s", result.tag)
            self.notes = summarize_notes(result.notes)
            self.checked.emit(True, result.tag, result.url)
        else:
            self.uptodate.emit()
            self.checked.emit(False, result.tag, result.url)


def open_releases_page(url: str = RELEASES_URL) -> None:
    """用系统浏览器打开下载页。

    走国内镜像入口（``version.mirror_url``）：github.com 国内直连常常打不开，
    用户点了「打开下载页」却卡在打不开的页面上，等于更新这条路走不通。
    """
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(mirror_url(url or RELEASES_URL)))
    except Exception as e:
        logger.warning("打开下载页失败: %s", e)
