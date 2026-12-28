"""后台线程：下载新版安装包（带进度，可取消，镜像优先 + 直连兜底）。"""
from __future__ import annotations

import os

from PySide6.QtCore import QThread, Signal

import requests

from app import updater

#: (连接超时, 读取超时)：连接超时短一点，连不上时尽快切下一个地址
_TIMEOUT = (10, 30)
_CHUNK = 1 << 16


class UpdateDownloadWorker(QThread):
    """把新版安装包下到磁盘。

    :signal progress: 0~100 的进度百分比
    :signal done: 下载完成，参数是本地文件路径
    :signal failed: 所有候选地址都失败时的原因
    """

    progress = Signal(int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, urls, dest: str, parent=None) -> None:
        super().__init__(parent)
        self._urls = [urls] if isinstance(urls, str) else list(urls)
        self._dest = dest
        self._cancel = False

    def cancel(self) -> None:
        """用户点了取消：下载循环下一圈就退出，不发任何信号。"""
        self._cancel = True

    def _download_one(self, url: str, tmp: str) -> None:
        """尝试一个地址；返回的不是像样的安装程序就报错，交给调用方换地址。"""
        with requests.get(url, stream=True, timeout=_TIMEOUT,
                          headers={"User-Agent": "ncmp-desktop"}) as resp:
            resp.raise_for_status()
            if "text/html" in (resp.headers.get("Content-Type") or "").lower():
                raise ValueError("镜像返回了网页而不是安装程序")
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            first_chunk = True
            with open(tmp, "wb") as fp:
                for chunk in resp.iter_content(chunk_size=_CHUNK):
                    if self._cancel:
                        return
                    if not chunk:
                        continue
                    if first_chunk:
                        first_chunk = False
                        if not chunk.startswith(b"MZ"):
                            raise ValueError("下载的不是 Windows 安装程序")
                    fp.write(chunk)
                    got += len(chunk)
                    if total > 0:
                        self.progress.emit(min(100, got * 100 // total))
        if self._cancel:
            return
        if not updater.validate_setup(tmp):
            raise ValueError("下载的安装程序不完整")
        os.replace(tmp, self._dest)

    def run(self) -> None:  # noqa: D401
        tmp = f"{self._dest}.part"
        errors = []
        for url in self._urls:
            if self._cancel:
                break
            try:
                self._download_one(url, tmp)
                if self._cancel:
                    break
                self.progress.emit(100)
                self.done.emit(self._dest)
                return
            except Exception as e:
                errors.append(f"{url.split('/')[2]}: {e}")
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        if not self._cancel:
            self.failed.emit("；".join(errors) or "没有可用的下载地址")
