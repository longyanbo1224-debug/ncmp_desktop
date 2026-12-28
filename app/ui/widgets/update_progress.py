"""下载新版安装包的进度对话框。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from app.ui import dialogs, theme


class UpdateProgressDialog(dialogs.FramelessDialog):
    """下载更新时的进度弹窗。点「取消」发 ``cancelled`` 并关掉自己。"""

    cancelled = Signal()

    def __init__(self, parent, version: str) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle("正在更新 ncmp desktop")
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        m = dialogs.SHADOW_MARGIN
        root.setContentsMargins(theme.SP_5 + m, theme.SP_4 + m,
                                theme.SP_5 + m, theme.SP_4 + m)
        root.setSpacing(theme.SP_3)

        heading = QLabel(f"正在更新到 {version}")
        heading.setObjectName("sectionHeading")
        heading.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        root.addWidget(heading)

        self._status = QLabel("正在下载安装包…")
        self._status.setObjectName("subtitle")
        root.addWidget(self._status)

        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setTextVisible(False)
        root.addWidget(self._bar)

        row = QHBoxLayout()
        row.addStretch(1)
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setObjectName("secondaryButton")
        self._cancel_btn.clicked.connect(self._on_cancel)
        row.addWidget(self._cancel_btn)
        root.addLayout(row)

        # 焦点落在对话框本身，避免一打开就有焦点框
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()

    def set_progress(self, pct: int) -> None:
        pct = max(0, min(100, int(pct)))
        self._bar.setValue(pct)
        self._status.setText(f"正在下载安装包… {pct}%")

    def set_status(self, text: str) -> None:
        self._status.setText(text)

    def set_installing(self) -> None:
        """下载完了、正在替换文件：进度条走满，取消按钮不再可用。"""
        self._bar.setValue(100)
        self._status.setText("下载完成，正在安装并重启（通常 10–30 秒），请稍候…")
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.setText("安装中")

    def _on_cancel(self) -> None:
        self.cancelled.emit()
        self.reject()
