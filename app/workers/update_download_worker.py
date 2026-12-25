"""后台线程：下载新版安装包（带进度，可取消）。"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal

import requests

_TIMEOUT = 30
_CHUNK = 1 << 16


class UpdateDownloadWorker(QThread):
    """把新版安装包下到磁盘。

    :signal progress: 0~100 的进度百分比
    :signal done: 下载完成，参数是本地文件路径
    :signal failed: 失败原因
    """

    progress = Signal(int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, url: str, dest: str, parent=None) -> None:
        super().__init__(parent)
        self._url = url
        self._dest = dest
        self._cancel = False

    def cancel(self) -> None:
        """用户点了取消：下载循环下一圈就退出，不发任何信号。"""
        self._cancel = True

    def run(self) -> None:  # noqa: D401
        try:
            with requests.get(self._url, stream=True, timeout=_TIMEOUT,
                              headers={"User-Agent": "ncmp-desktop"}) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or 0)
                got = 0
                with open(self._dest, "wb") as fp:
                    for chunk in resp.iter_content(chunk_size=_CHUNK):
                        if self._cancel:
                            return
                        if not chunk:
                            continue
                        fp.write(chunk)
                        got += len(chunk)
                        if total > 0:
                            self.progress.emit(min(100, got * 100 // total))
            if self._cancel:
                return
            self.progress.emit(100)
            self.done.emit(self._dest)
        except Exception as e:
            if not self._cancel:
                self.failed.emit(str(e))
