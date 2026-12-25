"""登录页 —— 一张主卡，左扫码、右密码。

和别的页一样：页头（标题 + 一句说明）＋ 一张带投影的主卡。两种登录方式是并列的，
不再用页签切换——扫一眼就知道有哪两个口子。

- 左列：二维码（带描边的白色方框）＋ 状态 ＋ 重新生成
- 右列：手机号 + 明文密码 / MD5 密码 + 登录

通过 ``LoginWorker`` 信号异步更新 UI，避免阻塞主线程。
"""
import hashlib

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from app.ui import theme
from app.ui.icons import eye_icon
from app.ui.widgets.card import Card
from app.ui.widgets.password_edit import PasswordEdit
from app.workers.login_worker import LoginWorker

# 二维码显示边长
_QR_SIZE = 240

# 右列（密码表单）的最大宽度：再宽输入框就不好读了
_PWD_COL_MAX = 480


class LoginPage(QWidget):
    """登录页（扫码 + 密码双通道）。"""

    login_succeeded = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._worker = LoginWorker()

        root = QVBoxLayout(self)
        root.setContentsMargins(theme.PAGE_MARGIN, theme.PAGE_MARGIN,
                                theme.PAGE_MARGIN, theme.PAGE_MARGIN)
        root.setSpacing(theme.SP_4)

        title = QLabel("账号")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        subtitle = QLabel("扫码或用手机号 + 密码登录网易云音乐账号。登录成功后 Cookie 会自动写入，不用手动复制。")
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # 主卡：左扫码、右密码，中间一条竖线。整块贴着卡片左边距走（不居中，
        # 否则左侧会空出一大条）；左列宽就是二维码宽，右列吃剩下的宽度。
        card = Card(emphasis="primary", margins=(theme.SP_5, theme.SP_5,
                                                 theme.SP_5, theme.SP_5),
                    spacing=theme.SP_4)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_qr_column())
        row.addSpacing(theme.SP_5)
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(1)
        row.addWidget(rail)
        row.addSpacing(theme.SP_5)
        row.addWidget(self._build_pwd_column(), 1)
        card.body.addLayout(row)
        root.addWidget(card)

        root.addStretch(1)
        self._connect_signals()

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------
    def start(self) -> None:
        """启动扫码模式（首次进入页面时调用）。"""
        self.start_qr()

    def start_qr(self) -> None:
        """重新生成二维码并启动扫码流程。"""
        self._worker.start_qr()

    # ------------------------------------------------------------------
    # 左列：扫码
    # ------------------------------------------------------------------
    def _build_qr_column(self) -> QWidget:
        col = QWidget()
        col.setFixedWidth(_QR_SIZE)
        layout = QVBoxLayout(col)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SP_3)

        heading = QLabel("扫码登录")
        heading.setObjectName("sectionHeading")
        layout.addWidget(heading)

        tip = QLabel("打开网易云音乐 App，扫一扫下方二维码")
        tip.setObjectName("captionText")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        layout.addSpacing(theme.SP_1)

        # 左对齐（跟右列的表单一样贴着列左边），不要在列里居中
        self._qr_label = QLabel("等待二维码生成…")
        self._qr_label.setAlignment(Qt.AlignCenter)
        self._qr_label.setFixedSize(_QR_SIZE, _QR_SIZE)
        self._qr_label.setObjectName("qrFrame")
        self._qr_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(self._qr_label)

        self._qr_status_label = QLabel("")
        self._qr_status_label.setObjectName("captionText")
        self._qr_status_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._qr_status_label.setWordWrap(True)
        layout.addWidget(self._qr_status_label)

        regen_btn = QPushButton("重新生成二维码")
        regen_btn.setObjectName("secondaryButton")
        regen_btn.setFixedWidth(_QR_SIZE)
        regen_btn.clicked.connect(self.start_qr)
        layout.addWidget(regen_btn)

        layout.addStretch(1)
        return col

    # ------------------------------------------------------------------
    # 右列：密码
    # ------------------------------------------------------------------
    def _build_pwd_column(self) -> QWidget:
        col = QWidget()
        col.setMinimumWidth(280)
        col.setMaximumWidth(_PWD_COL_MAX)
        layout = QVBoxLayout(col)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SP_2)

        heading = QLabel("密码登录")
        heading.setObjectName("sectionHeading")
        layout.addWidget(heading)

        tip = QLabel("手机号 + 明文密码或 MD5 密码，二选一")
        tip.setObjectName("captionText")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        layout.addSpacing(theme.SP_2)

        layout.addWidget(self._field_label("手机号"))
        self._phone_edit = QLineEdit()
        self._phone_edit.setPlaceholderText("11 位手机号，如 13800138000")
        layout.addWidget(self._phone_edit)

        layout.addSpacing(theme.SP_1)

        layout.addWidget(self._field_label("明文密码"))
        self._pwd_edit = self._make_pwd_edit("明文密码（与 MD5 二选一）")
        layout.addWidget(self._pwd_edit)
        self._pwd_eye = self._attach_eye(self._pwd_edit)

        layout.addSpacing(theme.SP_1)

        layout.addWidget(self._field_label("MD5 密码"))
        self._md5_edit = self._make_pwd_edit("MD5 密码（更安全，推荐）")
        layout.addWidget(self._md5_edit)
        self._md5_eye = self._attach_eye(self._md5_edit)

        layout.addSpacing(theme.SP_3)

        buttons = QHBoxLayout()
        buttons.setSpacing(theme.SP_2)
        to_md5_btn = QPushButton("转成 MD5")
        to_md5_btn.setObjectName("secondaryButton")
        to_md5_btn.clicked.connect(self._convert_to_md5)
        buttons.addWidget(to_md5_btn)
        buttons.addStretch(1)
        login_btn = QPushButton("登录")
        login_btn.setObjectName("primaryButton")
        login_btn.setMinimumWidth(120)
        login_btn.clicked.connect(self._on_pwd_login_clicked)
        buttons.addWidget(login_btn)
        layout.addLayout(buttons)

        self._pwd_status_label = QLabel("")
        self._pwd_status_label.setObjectName("captionText")
        self._pwd_status_label.setWordWrap(True)
        layout.addWidget(self._pwd_status_label)

        layout.addStretch(1)
        return col

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("captionText")
        return label

    @staticmethod
    def _make_pwd_edit(hint: str) -> PasswordEdit:
        """密码框：等宽字 + 隐藏态小圆点（masked 属性走 QSS），placeholder 自绘。"""
        edit = PasswordEdit()
        edit.setObjectName("pwdEdit")
        edit.setProperty("masked", False)
        edit.ensurePolished()
        # 行高按普通输入框定，明文/掩码切换时行高不跳
        probe = QLineEdit()
        probe.ensurePolished()
        edit.setFixedHeight(probe.sizeHint().height())
        edit.set_masked(True)
        edit.set_hint(hint)
        return edit

    @staticmethod
    def _attach_eye(edit: PasswordEdit) -> QToolButton:
        """给密码框挂一个显隐开关。

        用 ``QToolButton`` 而不是 ``QCheckBox``：QCheckBox 即使设了 icon
        也仍会画一个勾选框，眼睛旁边多一个方框很难看。

        按钮直接放进 QLineEdit 自己的布局里（Qt 官方"清除按钮"的做法），
        由布局负责定位和随窗口缩放，不用手写 resizeEvent。
        """
        eye = QToolButton(edit)
        eye.setCheckable(True)
        eye.setIcon(eye_icon(False))
        eye.setIconSize(QSize(15, 15))
        eye.setCursor(Qt.PointingHandCursor)
        eye.setToolTip("显示密码")
        eye.setAutoRaise(True)
        eye.setFixedSize(22, 22)

        def _on_toggle(checked: bool) -> None:
            edit.set_masked(not checked)
            eye.setIcon(eye_icon(checked))
            eye.setToolTip("隐藏密码" if checked else "显示密码")

        eye.toggled.connect(_on_toggle)

        row = QHBoxLayout(edit)
        row.setContentsMargins(0, 0, 5, 0)
        row.setSpacing(0)
        row.addStretch(1)
        row.addWidget(eye)
        # 文字别跑到眼睛底下
        edit.setTextMargins(0, 0, 26, 0)
        return eye

    # ------------------------------------------------------------------
    # 槽
    # ------------------------------------------------------------------
    def _connect_signals(self) -> None:
        self._worker.qr_ready.connect(self._on_qr_ready)
        self._worker.qr_status.connect(self._on_qr_status)
        self._worker.login_result.connect(self._on_login_result)

    def _on_qr_ready(self, img_bytes: bytes) -> None:
        pixmap = QPixmap()
        if not pixmap.loadFromData(img_bytes, "PNG"):
            self._qr_label.setText("二维码加载失败")
            return
        scaled = pixmap.scaled(
            _QR_SIZE - 32, _QR_SIZE - 32, Qt.KeepAspectRatio,
            Qt.SmoothTransformation)
        self._qr_label.setPixmap(scaled)

    def _on_qr_status(self, text: str) -> None:
        self._qr_status_label.setText(text)

    def _on_login_result(self, ok: bool, msg: str) -> None:
        obj = "successText" if ok else "dangerText"
        self._pwd_status_label.setText(msg)
        self._pwd_status_label.setObjectName(obj)
        self._qr_status_label.setObjectName(obj)
        self._qr_status_label.setText("登录成功" if ok else msg)
        if ok:
            # 通知 MainWindow 跳回首页并刷新 Cookie 卡片
            self.login_succeeded.emit()

    # ------------------------------------------------------------------
    # 密码行为
    # ------------------------------------------------------------------
    def _convert_to_md5(self) -> None:
        plain = self._pwd_edit.text().strip()
        if not plain:
            self._pwd_status_label.setText("请先输入明文密码")
            self._pwd_status_label.setObjectName("dangerText")
            return
        md5 = hashlib.md5(plain.encode("utf-8")).hexdigest()
        self._md5_edit.setText(md5)
        self._pwd_edit.clear()
        self._pwd_status_label.setText("已转换为 MD5 并填入 MD5 字段（明文已清空）。")
        self._pwd_status_label.setObjectName("successText")

    def _on_pwd_login_clicked(self) -> None:
        phone = self._phone_edit.text().strip()
        if not phone:
            self._pwd_status_label.setText("请输入手机号")
            self._pwd_status_label.setObjectName("dangerText")
            return
        md5 = self._md5_edit.text().strip()
        plain = self._pwd_edit.text().strip()
        if md5:
            self._pwd_status_label.setText("登录中…")
            self._pwd_status_label.setObjectName("captionText")
            self._worker.start_pwd(phone, md5, use_md5=True)
        elif plain:
            self._pwd_status_label.setText("登录中…")
            self._pwd_status_label.setObjectName("captionText")
            self._worker.start_pwd(phone, plain, use_md5=False)
        else:
            self._pwd_status_label.setText("请至少填写一种密码")
            self._pwd_status_label.setObjectName("dangerText")
