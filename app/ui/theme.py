"""设计变量（design tokens）与样式表生成。

本模块是**全程序唯一的颜色／字体／尺寸来源**。页面代码不得再硬编码色值，
一律 ``from app.ui import theme`` 后取常量。

设计主张：**颜色只用来表示状态，品牌红只用来表示"可交互"。**
详见仓库根目录 ``DESIGN.md``。

QSS 由 :func:`build_qss` 在运行时生成，不再有 ``light.qss`` 文件——
避免"改了 theme.py 忘了重新生成 qss"的漂移。
"""
from __future__ import annotations

import os
import sys
from string import Template

from PySide6.QtCore import Qt

# ----------------------------------------------------------------------
# 颜色 —— 中性色（五个）
# ----------------------------------------------------------------------
GROUND = "#F3F4F6"   # 页面底色：偏冷的中性浅灰（v1.2.9 现代化）
PANEL = "#FFFFFF"    # 读数面板：输入框、日志、二维码框、卡片
INK = "#111827"      # 主要文字
MUTED = "#6B7280"    # 次要文字、说明文字、等待状态的文字（对比度 4.89:1）
RULE = "#E7E9EE"     # 细线、边框
CARD_BORDER = "#ECEEF2"  # 卡片描边：比 RULE 更淡一档，卡片靠投影分层

# ----------------------------------------------------------------------
# 颜色 —— 品牌色
# ----------------------------------------------------------------------
# 网易云音乐的品牌红。用 #C20C0C 而不是他们界面上的亮红 #EC4141：
# 亮红当文字只有 3.57:1、配白字当按钮只有 3.89:1，两边都不达标；
# #C20C0C 当文字 5.75:1、配白字 6.27:1，两种用法都够。
BRAND = "#C20C0C"
BRAND_HOVER = "#A50A0A"
BRAND_PRESSED = "#8C0808"
BRAND_DISABLED = "#E3A9A9"
# 选中态用的浅红底（导航、标签页）
BRAND_SOFT = "rgba(194, 12, 12, 0.08)"
BRAND_SOFT_HOVER = "rgba(194, 12, 12, 0.14)"

# ----------------------------------------------------------------------
# 颜色 —— 状态色（四个，每个只有一个含义）
# ----------------------------------------------------------------------
# 进行中：琥珀。**只能当填充色**——当文字色对比度只有 2.55:1，不达标。
#
# 为什么"进行中"不用品牌红：如果进行中也是红的，那么"正在跑"和"失败了"
# 就是同一个颜色，而且和主按钮撞车。琥珀把"正在干活"独立出来，
# 品牌红专职表示"可交互"，两者互不干扰。
RUNNING_FILL = "#E8A33D"
RUNNING_TEXT = "#8A5A0A"   # 琥珀色的文字替代，对比度 5.43:1

SUCCESS = "#2C7549"        # 成功
FAILED = "#B3352B"         # 失败（比品牌红更闷一点的砖红，靠图标＋"失败"二字再区分）
PENDING_TEXT = MUTED       # 等待（文字）：就是次要色，语义一致
PENDING_FILL = "#808080"   # 等待（图标）：≥3:1，符合非文字控件要求

# 任务状态 → 颜色。StepList / 电平表 / 状态行共用这一张表。
STATE_FILL = {
    "running": RUNNING_FILL,
    "success": SUCCESS,
    "failed": FAILED,
    "pending": PENDING_FILL,
    "cancelled": PENDING_FILL,
}
STATE_TEXT = {
    "running": RUNNING_TEXT,
    "success": SUCCESS,
    "failed": FAILED,
    "pending": PENDING_TEXT,
    "cancelled": PENDING_TEXT,
}

# 任务状态 → QSS 里的语义 objectName（状态行靠改 objectName + repolish 换色）
STATE_OBJECT = {
    "success": "successText",
    "failed": "dangerText",
    "cancelled": "warningText",
    "running": "captionText",
}


def state_fill(state: str) -> str:
    """取某状态对应的填充色；未知状态回退到等待灰。"""
    return STATE_FILL.get(state, PENDING_FILL)


def state_text(state: str) -> str:
    """取某状态对应的文字色；未知状态回退到等待灰。"""
    return STATE_TEXT.get(state, PENDING_TEXT)


# ----------------------------------------------------------------------
# 中性色的派生（悬停／按下／禁用），不对外暴露为语义
# ----------------------------------------------------------------------
_HOVER_BG = "#F1F3F5"      # 白底控件悬停
_PRESSED_BG = "#E6E9ED"    # 白底控件按下
# 扁平控件（按钮、下拉）：用填充色代替描边，和手机端的实心按钮/chip 一致
_CONTROL_BG = "#F1F3F5"
_CONTROL_HOVER = "#E7EAEE"
_CONTROL_PRESSED = "#DDE1E6"
_DISABLED_BG = "#F1F3F5"   # 禁用底
_DISABLED_FG = "#B6BCC4"   # 禁用文字
_DISABLED_BORDER = "#E7E9EE"
_HOVER_BORDER = "#CBD2DB"
_METER_TRACK = "#E6E8EC"   # 电平表未点亮的格子
_SCROLL_HANDLE = "#C7CDD4"
_SCROLL_HANDLE_HOVER = "#A9B1BA"
METER_TRACK = _METER_TRACK

# ----------------------------------------------------------------------
# 深色主题（"夜间值班"）
# ----------------------------------------------------------------------
# 深色**不是把浅色反相**：浅色里"面板比底色白"的层级，在深色里靠"面板比底色
# 亮一档"维持同一方向（面板永远比底亮）。两套主题因此共享同一组层级语义。
#
# 实现方式：把下面这张表里的同名全局变量**就地覆盖**。全程序的取值都写成
# ``theme.X``（模块属性访问），所以覆盖后各处自然拿到新值；``build_qss``
# 本身也是在调用时才读全局变量，因此重新 build 即得深色样式表。
#
# 已知限制：只在启动时决定（跟随系统），不做运行中切换——运行中切换需要
# 重建所有已经构造好的控件，收益远小于代价。
_DARK_OVERRIDE = {
    "GROUND": "#121416",
    "PANEL": "#191C1F",
    "INK": "#E8E9EA",
    "MUTED": "#9AA0A4",
    "RULE": "#2A2E31",
    "CARD_BORDER": "#232A2F",
    "BRAND": "#E85256",
    "BRAND_HOVER": "#F0666A",
    "BRAND_PRESSED": "#C93F44",
    "BRAND_DISABLED": "#5C2A2D",
    "BRAND_SOFT": "rgba(232, 82, 86, 0.14)",
    "BRAND_SOFT_HOVER": "rgba(232, 82, 86, 0.22)",
    "RUNNING_FILL": "#E0A85C",
    "RUNNING_TEXT": "#E0A85C",
    "SUCCESS": "#4FA97C",
    "FAILED": "#E06A5E",
    "PENDING_FILL": "#6E7377",
    "PENDING_TEXT_DARK": "#9AA0A4",
}

_DARK_INTERNALS = {
    "_HOVER_BG": "#22262A",
    "_PRESSED_BG": "#2A2E32",
    "_CONTROL_BG": "#23272A",
    "_CONTROL_HOVER": "#2B3034",
    "_CONTROL_PRESSED": "#32373B",
    "_DISABLED_BG": "#1E2225",
    "_DISABLED_FG": "#5E6367",
    "_DISABLED_BORDER": "#2A2E31",
    "_HOVER_BORDER": "#3A3F43",
    "_METER_TRACK": "#2C3033",
    "_SCROLL_HANDLE": "#3A3F43",
    "_SCROLL_HANDLE_HOVER": "#4A5054",
}

#: 当前主题模式："light" / "dark"
_mode = "light"

#: 浅色原值快照，用于在明暗之间来回切换（测试与用户手动切换都要用到）
_LIGHT_SNAPSHOT: dict = {}


def _snapshot_light() -> None:
    """把当前（浅色）全局色值记下来，供 set_mode 来回切。"""
    if _LIGHT_SNAPSHOT:
        return
    names = list(_DARK_OVERRIDE) + list(_DARK_INTERNALS) + ["PENDING_TEXT"]
    for name in names:
        value = globals().get(name)
        if value is not None:
            _LIGHT_SNAPSHOT[name] = value


def set_mode(mode: str) -> str:
    """切换明暗主题，返回实际生效的模式。

    覆盖模块全局色值 + 重算状态色表。调用方随后应重新 ``build_qss()``
    并 setStyleSheet（``apply_theme`` 已经这么做）。
    """
    global _mode, STATE_FILL, STATE_TEXT
    _snapshot_light()
    mode = "dark" if str(mode).lower() == "dark" else "light"
    if mode == "dark":
        globals().update(_DARK_INTERNALS)
        for name, value in _DARK_OVERRIDE.items():
            if name == "PENDING_TEXT_DARK":
                continue
            globals()[name] = value
        globals()["PENDING_TEXT"] = _DARK_OVERRIDE["PENDING_TEXT_DARK"]
    else:
        globals().update(_LIGHT_SNAPSHOT)
    _mode = mode
    # 状态色表是派生的，必须跟着重算
    STATE_FILL = {
        "running": globals()["RUNNING_FILL"],
        "success": globals()["SUCCESS"],
        "failed": globals()["FAILED"],
        "pending": globals()["PENDING_FILL"],
        "cancelled": globals()["PENDING_FILL"],
    }
    STATE_TEXT = {
        "running": globals()["RUNNING_TEXT"],
        "success": globals()["SUCCESS"],
        "failed": globals()["FAILED"],
        "pending": globals()["PENDING_TEXT"],
        "cancelled": globals()["PENDING_TEXT"],
    }
    return mode


def current_mode() -> str:
    return _mode


def detect_system_mode() -> str:
    """跟随系统深浅色：Windows 读注册表，其余平台默认浅色。"""
    if sys.platform != "win32":
        return "light"
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
    except Exception:
        return "light"


# ----------------------------------------------------------------------
# 字体
# ----------------------------------------------------------------------
# 前两个是随包分发的子集化字体（OFL，见 app/ui/fonts/OFL.txt）；
# 后面是系统降级链，保证没有随包字体时也不会难看。
FONT_DISPLAY = ('"NCMP Serif SC", "Noto Serif SC", "Source Han Serif SC", '
                '"Songti SC", SimSun, serif')
FONT_UI = ('"NCMP Sans SC", "Noto Sans SC", "Source Han Sans SC", '
           '"HarmonyOS Sans SC", "Microsoft YaHei UI", sans-serif')
FONT_DATA = 'Consolas, "Cascadia Mono", monospace'

# 字号阶梯。
#
# 用户反馈内容区整体偏大（不只是字，输入框也跟着大），所以整体收一档：
# 正文 14 → 13，控件内边距同步缩小，输入框高度从 38px 降到 ~31px。
# 13px 是 Windows 中文桌面程序最主流的正文尺寸，网易云自己也是这一档。
#
# 比值 34/20/15/13/12 —— 底部三档挨得近是 UI 阶梯的正常形态，
# 正文和说明本来就不需要拉开距离，靠字重和颜色区分就够。
FS_DISPLAY = 34
FS_TITLE = 22      # 页标题与日期（v1.2 从 20 提到 22，配合"值班簿"的页头）
FS_HEADING = 15
FS_BODY = 13
FS_CAPTION = 12
FS_DATA = 12
#: 密码框隐藏态掩码圆点（●）用的小字号：12px 的圆点太醒目，收一档
FS_MASK = 8

# ----------------------------------------------------------------------
# 圆角与间距
# ----------------------------------------------------------------------
# 控件变小后圆角也要跟着收，否则 6px 圆角配 31px 高的按钮会显得肥。
# v1.2 起向手机端看齐：圆角加大一档（手机端按钮是 10~12dp），
# 让"方盒子"变成"圆角块"，两端的视觉语言才是一套。
R_CONTROL = 10
R_PANEL = 16
#: 次级卡片：扁平、无投影，圆角小一档
R_CARD = 12
#: 主卡：每屏唯一一张，圆角更大 + 唯一一层投影
R_CARD_HERO = 20

SP_1, SP_2, SP_3, SP_4, SP_5, SP_6, SP_7 = 4, 8, 12, 16, 24, 32, 48

PAGE_MARGIN = SP_5      # 页面边距 24（原 32，配合整体收一档）
GROUP_GAP = SP_5        # 分组之间 24

# ----------------------------------------------------------------------
# 左侧导航
# ----------------------------------------------------------------------
# 140px 时单项只需要 80px，装得下但**比例太瘦**（140/1100 = 12.7%），
# 看起来像一条细缝。加到 176（16%）才对得上常见侧栏的比例。
NAV_WIDTH = 208
NAV_ICON = 18

# ----------------------------------------------------------------------
# 表单列宽上限
# ----------------------------------------------------------------------
# 设置页原来让输入框横跨整个内容区（实测 677px，占可用宽 79%）。
# 13px 汉字宽 13px，扣掉标签列后正文控制在 40 字以内，落在可读区间。
FORM_MAX_WIDTH = 620
CAPTION_MAX_WIDTH = 560

# ----------------------------------------------------------------------
# 窗口
# ----------------------------------------------------------------------
WINDOW_DEFAULT = (1100, 700)
WINDOW_MINIMUM = (900, 600)

# 电平表格数（40 格 = 每格 2.5%）
METER_SEGMENTS = 40
METER_HEIGHT = 12
METER_GAP = 3

# ----------------------------------------------------------------------
# 路径
# ----------------------------------------------------------------------
_HERE = os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts: str) -> str:
    """资源路径解析：PyInstaller 打包后从 ``sys._MEIPASS`` 读，开发模式从源码目录读。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, *parts)
    return os.path.join(os.path.dirname(_HERE), *parts)


def repo_resource_path(*parts: str) -> str:
    """仓库根 ``resources/`` 下的资源。

    打包后 ``--add-data "resources\\...;resources"`` 会把它放到
    ``_internal/resources/``，与上面的 ``resource_path`` 同一个 ``_MEIPASS`` 根；
    开发模式则回到仓库根目录。
    """
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, *parts)
    return os.path.join(os.path.dirname(os.path.dirname(_HERE)), *parts)


def fonts_dir() -> str:
    """随包字体目录。"""
    return resource_path("ui", "fonts")


def assets_dir() -> str:
    """随包样式资源目录（勾选图标等）。"""
    return resource_path("ui", "styles")


def _qss_url(path: str) -> str:
    """把本地路径转成 QSS 里 url() 能用的形式（统一正斜杠）。"""
    return path.replace("\\", "/")


_CHECK_PNG = _qss_url(os.path.join(assets_dir(), "check.png"))


# ----------------------------------------------------------------------
# 样式表
# ----------------------------------------------------------------------
_QSS = Template("""
/* ==================================================================
   ncmp desktop —— 由 app/ui/theme.py 生成，请勿手工编辑本文件。
   改样式请改 theme.py 里的变量或下面的模板。
   ================================================================== */

/* ---- 基础 ---- */
/* 底色只铺在容器层（主窗口 / 栈）。不能给全局 QWidget 上底色：那样卡片内部
   那些普通 QWidget 容器会各自刷一层底色，把白色卡片盖成灰的。 */
QWidget {
    color: $INK;
    font-family: $FONT_UI;
    font-size: ${FS_BODY}px;
}

/* 底色只给主窗口里的页面栈（#pageStack）铺。不能用裸的 QStackedWidget：
   QTabWidget 内部也是一个 QStackedWidget，那样页签里的内容区会被刷成灰底，
   把白色卡片/页面盖掉。 */
QMainWindow, QWidget#centralWidget, QStackedWidget#pageStack {
    background-color: $GROUND;
}

/* 滚动区透明：页面底色由栈提供，滚动容器（视口／内容）不该再铺一层，
   否则卡片白底之外的区域会被刷成别的颜色 */
QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {
    background: transparent;
}

/* 标签／复选框自己不带底，否则在白色面板里会露出一块底色方块 */
QLabel, QCheckBox, QRadioButton, QGroupBox {
    background: transparent;
}

/* ---- 左侧导航 ---- */
/* 侧栏是白色面板，右侧一条细线过渡到内容区（v1.2.9 卡片化） */
QWidget#sidebar {
    background-color: $PANEL;
    border-right: 1px solid $RULE;
}

QListWidget#navList {
    background: transparent;
    border: none;
    outline: none;
    padding: ${SP_2}px ${SP_3}px;
}

QListWidget#navList::item {
    padding: 10px ${SP_3}px;
    border: none;
    border-radius: ${R_CONTROL}px;
    color: $INK;
}

/* 侧栏顶部的品牌名与版本号 */
QLabel#navBrand {
    font-family: $FONT_DISPLAY;
    font-size: 18px;
    font-weight: 700;
    color: $INK;
}

QLabel#navVersion {
    font-size: ${FS_CAPTION}px;
    color: $MUTED;
}

QListWidget#navList::item:hover {
    background-color: $BRAND_SOFT;
}

QListWidget#navList::item:selected {
    background-color: $BRAND_SOFT;
    color: $BRAND;
    font-weight: 600;
}

/* ---- 按钮 ---- */
QPushButton {
    background-color: $CONTROL_BG;
    color: $INK;
    /* 扁平：没有描边，只靠填充区分层级。透明边框保留 1px 是为了跟焦点态同尺寸 */
    border: 1px solid transparent;
    border-radius: ${R_CONTROL}px;
    padding: 7px 16px;
    min-height: 20px;
}

QPushButton:hover {
    background-color: $CONTROL_HOVER;
    border-color: transparent;
}

QPushButton:pressed {
    background-color: $CONTROL_PRESSED;
}

QPushButton:disabled {
    color: $DISABLED_FG;
    background-color: $DISABLED_BG;
    border-color: $DISABLED_BORDER;
}

/* 键盘焦点：边框加粗到 2px 的同时把内边距各减 1px，
   控件外框尺寸完全不变，不会引起重排。 */
/* 键盘焦点：1px 品牌色描边（与底边框同宽，不引起重排）。
   不用 2px 粗框——按钮点完之后焦点会一直挂着，粗框看起来像"被选中"，
   在红底按钮上尤其像贴了个黑边。 */
QPushButton:focus {
    border: 1px solid $BRAND;
}

/* 主按钮：网易云品牌红实心。 */
QPushButton#primaryButton {
    background-color: $BRAND;
    color: $PANEL;
    border: 1px solid $BRAND;
    font-weight: 600;
}

QPushButton#primaryButton:hover {
    background-color: $BRAND_HOVER;
    border-color: $BRAND_HOVER;
}

QPushButton#primaryButton:pressed {
    background-color: $BRAND_PRESSED;
    border-color: $BRAND_PRESSED;
}

QPushButton#primaryButton:disabled {
    background-color: $BRAND_DISABLED;
    border-color: $BRAND_DISABLED;
    color: #FFFFFF;
}

/* 红底上再画红框看不见，用压深一档的红 */
QPushButton#primaryButton:focus {
    border: 1px solid $BRAND_PRESSED;
}

/* 次按钮：浅灰填充 + 1px 细边。
   完全没有边框时，它和"禁用"看着一样，用户认不出这是按钮。 */
QPushButton#secondaryButton {
    background-color: $CONTROL_BG;
    color: $INK;
    border: 1px solid $RULE;
}

QPushButton#secondaryButton:hover {
    background-color: $CONTROL_HOVER;
    border-color: $HOVER_BORDER;
}

/* 文字按钮：无边框，用于次要动作 */
QPushButton#textButton {
    background: transparent;
    border: 1px solid transparent;
    color: $BRAND;
    padding: 6px 8px;
}

QPushButton#textButton:hover {
    background-color: $BRAND_SOFT;
}

QPushButton#dangerButton {
    background-color: $CONTROL_BG;
    color: $FAILED;
    border: 1px solid transparent;
}

QPushButton#dangerButton:hover {
    border-color: $FAILED;
}

/* 纯图标按钮（密码显隐的眼睛） */
QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: ${R_CONTROL}px;
    padding: 3px;
}

QToolButton:hover {
    background-color: $BRAND_SOFT;
}

QToolButton:checked {
    background-color: $BRAND_SOFT;
}

QToolButton:focus {
    border: 1px solid $BRAND;
}

/* ---- 输入控件 ---- */
QLineEdit, QSpinBox, QPlainTextEdit, QTextEdit {
    background-color: $PANEL;
    color: $INK;
    border: 1px solid $RULE;
    border-radius: ${R_CONTROL}px;
    padding: 5px 8px;
    selection-background-color: $BRAND;
    selection-color: $PANEL;
}

/* 下拉：和输入框同款（白底 + 细边），点开是系统列表 */
QComboBox {
    background-color: $PANEL;
    color: $INK;
    border: 1px solid $RULE;
    border-radius: ${R_CONTROL}px;
    padding: 5px 8px;
    min-height: 20px;
}

QComboBox:hover {
    border-color: $HOVER_BORDER;
}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {
    border: 2px solid $BRAND;
    padding: 4px 7px;
}

QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled,
QPlainTextEdit:disabled, QTextEdit:disabled {
    background-color: $DISABLED_BG;
    color: $DISABLED_FG;
}

QLineEdit:read-only {
    background-color: $DISABLED_BG;
}

/* 密码框（widgets/password_edit.PasswordEdit，objectName 都是 pwdEdit）：等宽字；
   隐藏态掩码圆点用更小一档字号，免得 ● 太醒目。这里必须走 QSS + 动态属性而不是
   setFont——QSS 的 font-size 会盖掉 setFont，只有属性变化后重新 polish 才能改字号。 */
QLineEdit#pwdEdit {
    font-family: $FONT_DATA;
    font-size: ${FS_BODY}px;
}

QLineEdit#pwdEdit[masked="true"] {
    font-size: ${FS_MASK}px;
}

QComboBox::drop-down {
    border: none;
    width: 26px;
}

/* 下拉箭头必须自带图片：样式表一旦接管 ::down-arrow，默认箭头就不画了，
   框会看起来像普通输入框。深浅色各一张，按当前主题取。 */
QComboBox::down-arrow {
    image: url("$CHEVRON_PNG");
    width: 10px;
    height: 10px;
    margin-right: 6px;
}

/* 数字框：去掉上下小箭头（直接键入更快，箭头在小尺寸下也画得很脏） */
QSpinBox::up-button, QSpinBox::down-button,
QTimeEdit::up-button, QTimeEdit::down-button {
    width: 0;
    border: none;
}

QComboBox QAbstractItemView {
    background-color: $PANEL;
    border: 1px solid $RULE;
    /* 不要圆角：弹出列表按矩形裁切，圆角会在最后一行下面留出缺口，
       看起来像"最后一项下面还空了一行" */
    selection-background-color: $BRAND_SOFT;
    selection-color: $BRAND;
    outline: none;
}

/* 列表项自己撑高度：沿用 view 的 padding 会在首行上方留一条空白 */
QComboBox QAbstractItemView::item {
    min-height: 26px;
    padding-left: ${SP_2}px;
}

/* 日志：唯一的等宽面板 */
QPlainTextEdit#logView {
    background-color: $PANEL;
    border: none;
    border-radius: ${R_PANEL}px;
    padding: ${SP_3}px;
    color: $INK;
}

/* ---- 进度条（下载更新用）---- */
QProgressBar {
    background-color: $METER_TRACK;
    border: none;
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
}

QProgressBar::chunk {
    background-color: $BRAND;
    border-radius: 4px;
}

/* ---- 面板 ---- */
/* 次级卡片：扁平、无投影，圆角小一档。绝大多数分组成它。 */
QFrame#panel, QFrame#card, QFrame#cookieCard {
    background-color: $PANEL;
    border: 1px solid $CARD_BORDER;
    border-radius: ${R_CARD}px;
}

/* 主卡：每屏唯一一张，圆角更大，投影由 Card 在代码里加（QSS 没有 box-shadow）。
   靠"一张有投影 + 其余扁平"把主次拉开，而不是每张都一样。 */
QFrame#cardPrimary {
    background-color: $PANEL;
    border: 1px solid $CARD_BORDER;
    border-radius: ${R_CARD_HERO}px;
}

/* 右栏：不是卡片，是一条竖线隔开的"旁注"（手机端没有卡片，桌面端也收掉） */
QFrame#rail {
    background: transparent;
    border: none;
    border-left: 1px solid $RULE;
}

/* 一条细线（分组之间的分隔、设置页的分组标题下划线） */
QFrame#rule {
    background-color: $RULE;
    border: none;
    min-height: 1px;
    max-height: 1px;
}

/* ---- 文字分级 ---- */
QLabel#pageTitle {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_TITLE}px;
    font-weight: 600;
    color: $INK;
}

/* 首页那句状态陈述。全界面唯一的展示级文字。 */
QLabel#displayStatement {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_DISPLAY}px;
    font-weight: 700;
    color: $INK;
}

QLabel#sectionTitle, QLabel#sectionHeading {
    font-size: ${FS_HEADING}px;
    font-weight: 600;
    color: $INK;
}

QLabel#subtitle {
    color: $MUTED;
    font-size: ${FS_BODY}px;
}

QLabel#captionText {
    color: $MUTED;
    font-size: ${FS_CAPTION}px;
}

/* 等宽数字：记录表、分数、耗时、百分比 */
QLabel#dataText {
    font-family: $FONT_DATA;
    font-size: ${FS_DATA}px;
    color: $INK;
}

QLabel#dataTextMuted {
    font-family: $FONT_DATA;
    font-size: ${FS_DATA}px;
    color: $MUTED;
}

QLabel#brandText  { color: $BRAND; }
QLabel#successText { color: $SUCCESS; }
QLabel#dangerText  { color: $FAILED; }
QLabel#warningText { color: $RUNNING_TEXT; }
QLabel#infoText    { color: $INK; }

QLabel#emptyState {
    color: $MUTED;
    font-size: ${FS_BODY}px;
}

/* 首页顶部提示条：品牌红实心，2.5 秒后消失 */
QLabel#toast {
    background-color: $BRAND;
    color: $PANEL;
    border-radius: ${R_CONTROL}px;
    padding: 12px 16px;
    font-size: ${FS_BODY}px;
}

/* ---- 曲目表（v1.2 核心组件，见 docs/DESIGN.md §4.1）----
   曲目行不是卡片：没有圆角、没有阴影，只有序号、名字、档位和一条细线。
   批注用宋体，是"引文"不是"数据"，所以不走等宽。 */
QLabel#trackIndex {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_CAPTION}px;
    color: $MUTED;
}

QLabel#trackName {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_HEADING}px;
    font-weight: 600;
    color: $INK;
}

QLabel#trackMeta {
    font-size: ${FS_CAPTION}px;
    color: $MUTED;
}

/* 档位标：4⁄5。属于展示层，用宋体表格式数字，不用等宽 */
QLabel#tierMark {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_HEADING}px;
    font-weight: 600;
    color: $INK;
}

QLabel#trackState {
    font-size: ${FS_CAPTION}px;
    color: $MUTED;
}

QLabel#noteText {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_BODY}px;
    color: $INK;
}

QLabel#noteTextEmpty {
    font-family: $FONT_DISPLAY;
    font-size: ${FS_BODY}px;
    color: $MUTED;
}

/* 批注左侧的竖线：引文标记 */
QFrame#noteRule {
    background-color: $RULE;
    border: none;
    min-width: 1px;
    max-width: 1px;
}

/* 曲目行之间的分隔线 */
QFrame#rowRule {
    background-color: $RULE;
    border: none;
    min-height: 1px;
    max-height: 1px;
}

/* 折叠区标题（运行详情） */
QLabel#disclosure {
    color: $BRAND;
    font-size: ${FS_CAPTION}px;
}

/* ---- 应用内通知气泡（右下角，见 widgets/toast.py）----
   系统托盘气泡的样式由操作系统决定，改不了，所以自己画一个。 */
QWidget#toastPanel {
    background-color: $PANEL;
    border: 1px solid $RULE;
    border-radius: ${R_PANEL}px;
}

QLabel#toastTitle {
    background: transparent;
    font-size: ${FS_BODY}px;
    font-weight: 600;
    color: $INK;
}

QLabel#toastBody {
    background: transparent;
    font-size: ${FS_CAPTION}px;
    color: $MUTED;
}

/* ---- 步骤树 ---- */
QTreeWidget {
    background-color: $PANEL;
    border: none;
    border-radius: ${R_PANEL}px;
    outline: none;
    alternate-background-color: $PANEL;
}

QTreeWidget::item {
    padding: 7px 2px;
    border: none;
}

QTreeWidget::item:hover {
    background-color: $HOVER_BG;
}

QTreeWidget::item:selected {
    background-color: $BRAND_SOFT;
    color: $INK;
}

QHeaderView::section {
    background-color: $PANEL;
    color: $MUTED;
    font-size: ${FS_CAPTION}px;
    padding: 8px ${SP_3}px;
    border: none;
    border-bottom: 1px solid $RULE;
}

/* ---- 滚动条 ---- */
QScrollBar:vertical {
    background: transparent;
    width: 12px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: $SCROLL_HANDLE;
    border-radius: 6px;
    min-height: 36px;
}

QScrollBar::handle:vertical:hover {
    background: $SCROLL_HANDLE_HOVER;
}

QScrollBar:horizontal {
    background: transparent;
    height: 12px;
    margin: 0;
}

QScrollBar::handle:horizontal {
    background: $SCROLL_HANDLE;
    border-radius: 6px;
    min-width: 36px;
}

QScrollBar::handle:horizontal:hover {
    background: $SCROLL_HANDLE_HOVER;
}

QScrollBar::add-line, QScrollBar::sub-line {
    height: 0;
    width: 0;
    border: none;
    background: none;
}

QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}

/* ---- 菜单 ---- */
QMenu {
    background-color: $PANEL;
    border: 1px solid $CARD_BORDER;
    border-radius: ${R_PANEL}px;
    padding: ${SP_2}px;
}

QMenu::item {
    padding: 8px ${SP_5}px;
    border-radius: ${R_CONTROL}px;
}

/* 图标列：Qt 默认把菜单图标贴在行首，离文字远。padding-left 的一半会变成实际位移
   （图标在图标列里居中），28px → 往文字方向挪 14px */
QMenu::icon {
    padding-left: 28px;
}

QMenu::item:selected {
    background-color: $BRAND_SOFT;
    color: $BRAND;
}

QMenu::separator {
    height: 1px;
    background: $RULE;
    margin: ${SP_1}px ${SP_2}px;
}

/* ---- 标签页：和导航一样，选中是浅红底＋品牌红字 ---- */
QTabWidget::pane {
    border: none;
    background: transparent;
}

QTabBar {
    background: transparent;
}

QTabBar::tab {
    background: transparent;
    color: $MUTED;
    padding: 9px 20px;
    border: 1px solid transparent;
    border-radius: ${R_CONTROL}px;
    margin-right: ${SP_1}px;
    font-size: ${FS_BODY}px;
}

QTabBar::tab:hover {
    color: $BRAND;
    background: $BRAND_SOFT;
}

QTabBar::tab:selected {
    background: $BRAND_SOFT;
    color: $BRAND;
    font-weight: 600;
}

QTabBar::tab:focus {
    border: 1px solid $BRAND;
}

/* ---- 复选框 ---- */
QCheckBox {
    spacing: 8px;
    color: $INK;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
}

/* 复选框用"圆角方块"，不是圆形：17px 的框套 8px 圆角会变成圆圈，
   和单选按钮撞脸。 */
QCheckBox::indicator:unchecked {
    background-color: $PANEL;
    border: 1px solid $HOVER_BORDER;
    border-radius: 4px;
}

QCheckBox::indicator:unchecked:hover {
    border-color: $BRAND;
}

QCheckBox::indicator:checked {
    background-color: $BRAND;
    border: 1px solid $BRAND;
    border-radius: 4px;
    image: url("$CHECK_PNG");
}

QCheckBox::indicator:disabled {
    background-color: $DISABLED_BG;
    border-color: $DISABLED_BORDER;
}

QCheckBox::indicator:focus {
    border: 1px solid $BRAND;
}

/* ---- 二维码框 ---- */
QLabel#qrFrame {
    background: $PANEL;
    border: 1px solid $RULE;
    border-radius: ${R_PANEL}px;
}

/* ---- 对话框 ---- */
QDialog {
    background-color: $PANEL;
}

/* 无边框对话框（dialogs.FramelessDialog）：面板由 paintEvent 自绘——四周要留
   一圈透明边给投影，所以这里不能用 QSS 铺满整个窗口，只把默认底色去掉。 */
QDialog#framelessDialog {
    background: transparent;
    border: none;
}

/* ---- 工具提示 ---- */
QToolTip {
    background-color: #3C3C3C;
    color: $PANEL;
    border: none;
    padding: 7px ${SP_3}px;
    border-radius: ${R_CONTROL}px;
    font-size: ${FS_CAPTION}px;
}
""")


def build_qss() -> str:
    """生成完整样式表。"""
    chevron = _qss_url(os.path.join(
        assets_dir(), "chevron_dark.png" if _mode == "dark" else "chevron_light.png"))
    return _QSS.substitute(
        GROUND=GROUND, PANEL=PANEL, INK=INK, MUTED=MUTED, RULE=RULE,
        CARD_BORDER=CARD_BORDER,
        BRAND=BRAND, BRAND_HOVER=BRAND_HOVER, BRAND_PRESSED=BRAND_PRESSED,
        BRAND_DISABLED=BRAND_DISABLED,
        BRAND_SOFT=BRAND_SOFT, BRAND_SOFT_HOVER=BRAND_SOFT_HOVER,
        HOVER_BG=_HOVER_BG, PRESSED_BG=_PRESSED_BG,
        CONTROL_BG=_CONTROL_BG, CONTROL_HOVER=_CONTROL_HOVER,
        CONTROL_PRESSED=_CONTROL_PRESSED,
        DISABLED_BG=_DISABLED_BG, DISABLED_FG=_DISABLED_FG,
        DISABLED_BORDER=_DISABLED_BORDER, HOVER_BORDER=_HOVER_BORDER,
        SCROLL_HANDLE=_SCROLL_HANDLE,
        SCROLL_HANDLE_HOVER=_SCROLL_HANDLE_HOVER,
        METER_TRACK=_METER_TRACK,
        RUNNING_FILL=RUNNING_FILL, RUNNING_TEXT=RUNNING_TEXT,
        SUCCESS=SUCCESS, FAILED=FAILED,
        FONT_DISPLAY=FONT_DISPLAY, FONT_UI=FONT_UI, FONT_DATA=FONT_DATA,
        FS_BODY=FS_BODY, FS_TITLE=FS_TITLE, FS_DISPLAY=FS_DISPLAY,
        FS_HEADING=FS_HEADING, FS_CAPTION=FS_CAPTION, FS_DATA=FS_DATA,
        FS_MASK=FS_MASK,
        R_CONTROL=R_CONTROL, R_PANEL=R_PANEL,
        R_CARD=R_CARD, R_CARD_HERO=R_CARD_HERO,
        SP_1=SP_1, SP_2=SP_2, SP_3=SP_3, SP_4=SP_4, SP_5=SP_5, SP_6=SP_6,
        CHECK_PNG=_CHECK_PNG,
        CHEVRON_PNG=chevron,
    )


def load_bundled_fonts() -> int:
    """把 ``app/ui/fonts/`` 下的随包字体注册进 Qt。返回成功加载的数量。

    没有随包字体时返回 0，此时字体栈自动降级到系统字体（见 ``FONT_*``）。
    """
    from PySide6.QtGui import QFontDatabase

    directory = fonts_dir()
    if not os.path.isdir(directory):
        return 0
    loaded = 0
    for name in sorted(os.listdir(directory)):
        if not name.lower().endswith((".ttf", ".otf")):
            continue
        try:
            if QFontDatabase.addApplicationFont(os.path.join(directory, name)) != -1:
                loaded += 1
        except Exception:
            pass
    return loaded


def reduced_motion() -> bool:
    """Windows 上是否关掉了窗口动画（"在 Windows 中显示动画"）。

    关掉时跳过电平表那一下 250ms 的闪亮。非 Windows 返回 False。
    """
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Control Panel\Desktop\WindowMetrics",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "MinAnimate")
            return str(value).strip() == "0"
    except Exception:
        return False


def prepare_popup(widget) -> None:
    """让弹出菜单真正按样式表画圆角。

    Qt 的 QMenu 是独立顶层窗口，默认没有半透明背景：QSS 里写的 border-radius
    会被系统的方形窗口裁掉。开半透明背景 + 去掉系统投影，圆角才会按样式表裁出来。
    不再额外挂 QGraphicsDropShadowEffect：挂在复用的 QMenu 上会让 Windows 托盘
    第二次右键时菜单显示不出来（见 v1.2.9 托盘菜单修复）。
    """
    try:
        widget.setAttribute(Qt.WA_TranslucentBackground, True)
        widget.setWindowFlags(widget.windowFlags() | Qt.FramelessWindowHint
                              | Qt.NoDropShadowWindowHint)
    except Exception:
        pass


def apply_card_shadow(widget, *, blur: int = 28, dy: int = 6,
                      alpha: int = 44) -> None:
    """给卡片加一层柔和投影。

    QSS 没有 box-shadow，只能靠 QGraphicsDropShadowEffect。投影会画在控件
    矩形之外，所以卡片外面要留出布局边距（页面边距 / 卡片间距都留了）。
    """
    try:
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QGraphicsDropShadowEffect

        effect = QGraphicsDropShadowEffect(widget)
        effect.setBlurRadius(blur)
        effect.setOffset(0, dy)
        effect.setColor(QColor(0, 0, 0, alpha))
        widget.setGraphicsEffect(effect)
    except Exception:
        pass


def apply_theme(app, mode: str = "") -> None:
    """把主题套到 QApplication 上：Fusion 风格 + 随包字体 + 生成的样式表。

    用 Fusion 而不是 Windows 原生风格：Fusion 对各控件的渲染更一致，
    也更听 QSS 的话，不会出现原生控件和新配色打架的情况。

    :param mode: "light" / "dark"；留空则跟随系统深浅色设置。
    """
    try:
        app.setStyle("Fusion")
    except Exception:
        pass
    load_bundled_fonts()
    set_mode(mode or detect_system_mode())
    try:
        app.setStyleSheet(build_qss())
    except Exception:
        pass
