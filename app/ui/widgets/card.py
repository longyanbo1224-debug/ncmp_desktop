"""卡片：桌面端卡片化改版后的基本内容容器。

v1.2.9 的卡片分两档，主次分明，而不是每张都一样：

- **次卡**（默认，``Card()``）：扁平，无投影，圆角小一档。绝大多数分组成它。
- **主卡**（``Card(emphasis="primary")``）：每屏**唯一一张**，圆角更大，
  外加唯一一层柔和投影。用它标出这页最要紧的那块内容。

这样白纸灰底仍然成立，但"哪块是主角"一眼看得出来，不会有满屏同款卡片、同款阴影
的模板感。

用法::

    card = Card()                           # 次卡
    hero = Card(emphasis="primary")         # 主卡（每页最多一张）
    card.body.addWidget(QLabel("标题"))
"""
from PySide6.QtWidgets import QFrame, QVBoxLayout

from app.ui import theme


class Card(QFrame):
    """圆角卡片，自带一圈内边距。

    :param emphasis: ``"flat"``（默认，次卡，无投影）或 ``"primary"``
        （主卡，每屏唯一，带柔和投影）。
    """

    def __init__(self, parent=None, *, emphasis: str = "flat",
                 margins=None, spacing: int = theme.SP_3) -> None:
        super().__init__(parent)
        self.setObjectName("cardPrimary" if emphasis == "primary" else "card")
        layout = QVBoxLayout(self)
        if margins is None:
            margins = (theme.SP_5, theme.SP_4, theme.SP_5, theme.SP_4)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        #: 往卡片里加内容的布局（页面代码用 ``card.body.addWidget(...)``）
        self.body = layout
        if emphasis == "primary":
            theme.apply_card_shadow(self)
