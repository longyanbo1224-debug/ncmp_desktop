"""结构化步骤视图。

每行渲染一个步骤，状态用 QIcon 显示（成功 fa5s.check-circle / 进行中 fa5s.spinner /
失败 fa5s.times-circle / 等待 fa5s.circle / 已取消 fa5s.ban）。
步骤下面带歌曲子项，显示评分进度（done/total、歌名、分数）。

使用 ``QTreeWidget`` 实现：top-level 节点是步骤，子节点是歌曲。
"""
from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHeaderView, QLabel, QStackedWidget, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from app.ui import theme
from app.ui.icons import STEP_TEXTS, step_icon


class StepList(QWidget):
    """步骤+歌曲进度视图。

    API：
        addStep(name, status, elapsed) -> 新增一个步骤
        updateStep(name, status, elapsed) -> 更新已有步骤状态
        addProgress(done, total, song, score) -> 在当前 running 步骤下挂歌曲子项
        clear() -> 清空
    """

    def __init__(self, parent=None, *, compact: bool = False) -> None:
        """``compact``：放进窄栏时隐藏表头与第 2 列，靠图标+简短状态文字表达。"""
        super().__init__(parent)
        self._compact = compact
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(theme.SP_2)
        self._title = QLabel("任务步骤")
        self._title.setObjectName("sectionHeading")
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["项目", "状态", "用时/评分"])
        self._tree.setIndentation(12)
        self._tree.setUniformRowHeights(True)
        # 不用斑马纹：它和状态图标的颜色在抢注意力
        self._tree.setAlternatingRowColors(False)
        self._tree.setRootIsDecorated(True)
        # 自动拉伸第 0 列
        header = self._tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        if compact:
            header.hide()
            self._tree.setColumnHidden(2, True)
        self._layout.addWidget(self._title)

        # 空状态和树放进一个 QStackedWidget 互换：
        # 空状态占位套在同款白面板里，不会悬在树外面显得无所依附
        self._empty_label = QLabel("等待任务启动…")
        self._empty_label.setObjectName("emptyState")
        self._empty_label.setAlignment(Qt.AlignCenter)
        empty_panel = QFrame()
        empty_panel.setObjectName("panel")
        empty_lay = QVBoxLayout(empty_panel)
        empty_lay.setContentsMargins(0, 0, 0, 0)
        empty_lay.addWidget(self._empty_label)

        self._pager = QStackedWidget()
        self._pager.addWidget(empty_panel)   # index 0 = 空状态
        self._pager.addWidget(self._tree)    # index 1 = 步骤表
        self._pager.setCurrentIndex(0)
        self._layout.addWidget(self._pager, 1)

        # name -> QTreeWidgetItem
        self._step_items: Dict[str, QTreeWidgetItem] = {}

    # ------------------------------------------------------------------
    # 对外 API
    # ------------------------------------------------------------------
    def addStep(self, name: str, status: str, elapsed: float = 0.0) -> None:
        """新增步骤；如已存在则更新。"""
        item = self._step_items.get(name)
        if item is None:
            item = QTreeWidgetItem([name, STEP_TEXTS.get(status, STEP_TEXTS["pending"]),
                                     self._fmt_elapsed(elapsed)])
            self._apply_icon(item, status)
            self._tree.addTopLevelItem(item)
            self._step_items[name] = item
        else:
            self._apply_status(item, status, elapsed)
        # 确保可见
        self._tree.scrollToItem(item)
        # 已有步骤，切到步骤表
        self._pager.setCurrentIndex(1)

    def updateStep(self, name: str, status: str, elapsed: float = 0.0) -> None:
        """更新步骤状态。不存在则创建。"""
        self.addStep(name, status, elapsed)

    def addProgress(self, done: int, total: int, song: str, score: str) -> None:
        """在当前 running 步骤下挂歌曲子项。"""
        parent = self._find_running_step()
        if parent is None:
            # 没有正在跑的步骤，挂在临时根节点
            parent = self._ensure_misc_parent()
        progress = f"{done}/{total}" if total else str(done)
        if self._compact and score:
            # 紧凑模式隐藏了第 2 列，分数并进第 1 列，别把信息丢掉
            progress = f"{progress} · {score} 分"
        child = QTreeWidgetItem(parent, [
            song,
            progress,
            f"{score} 分" if score else "",
        ])
        child.setData(0, Qt.UserRole, "song")
        parent.setExpanded(True)
        self._tree.scrollToItem(child)

    def clear(self) -> None:
        self._tree.clear()
        self._step_items.clear()
        self._pager.setCurrentIndex(0)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    @staticmethod
    def _apply_icon(item: QTreeWidgetItem, status: str) -> None:
        """把状态对应的 QIcon 贴到第 0 列（项目名前）。"""
        try:
            item.setIcon(0, step_icon(status))
        except Exception:
            pass

    def _apply_status(self, item: QTreeWidgetItem, status: str, elapsed: float) -> None:
        item.setText(1, STEP_TEXTS.get(status, STEP_TEXTS["pending"]))
        self._apply_icon(item, status)
        item.setData(0, Qt.UserRole, status)
        if status == "running":
            item.setText(2, self._fmt_elapsed(elapsed))
        elif status == "success":
            item.setText(2, self._fmt_elapsed(elapsed))

    def _find_running_step(self) -> Optional[QTreeWidgetItem]:
        root = self._tree.invisibleRootItem()
        for i in range(root.childCount()):
            item = root.child(i)
            if item.data(0, Qt.UserRole) == "running":
                return item
        return None

    def _ensure_misc_parent(self) -> QTreeWidgetItem:
        if "评分进度" in self._step_items:
            return self._step_items["评分进度"]
        item = QTreeWidgetItem(["评分进度", STEP_TEXTS["pending"], ""])
        self._apply_icon(item, "pending")
        self._tree.addTopLevelItem(item)
        self._step_items["评分进度"] = item
        return item

    @staticmethod
    def _fmt_elapsed(elapsed: float) -> str:
        if elapsed is None or elapsed <= 0:
            return ""
        if elapsed < 60:
            return f"{elapsed:.1f}s"
        minutes = int(elapsed // 60)
        seconds = elapsed - minutes * 60
        return f"{minutes}m{seconds:.0f}s"
