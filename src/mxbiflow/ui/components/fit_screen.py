"""Keep the wizard's dialogs inside the rig's small screen (#320).

The rigs' screen is 1024x600 (:class:`~mxbiflow.driver.MXBIModel`'s default
``screen_size``). A dialog puts its groups in a :class:`ContentScrollArea` and
calls :func:`fit_to_screen` when shown: it is as large as its content, at most
the screen's available area, and the groups scroll when they do not fit, while
the messages and buttons stay visible.
"""

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtWidgets import QDialog, QFrame, QScrollArea, QWidget


class ContentScrollArea(QScrollArea):
    """Scrolls ``content``; asks for the content's full size, so it only scrolls when capped.

    The content keeps its natural height: it scrolls rather than squeezes.
    """

    def __init__(self, content: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidget(content)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        content.installEventFilter(self)
        self._keep_height(content)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest and isinstance(watched, QWidget):
            self._keep_height(watched)
        return super().eventFilter(watched, event)

    @staticmethod
    def _keep_height(content: QWidget) -> None:
        height = content.sizeHint().height()
        if content.minimumHeight() != height:
            content.setMinimumHeight(height)

    def sizeHint(self) -> QSize:
        content = self.widget()
        if content is None:
            return super().sizeHint()
        hint = content.sizeHint()
        return QSize(
            hint.width() + self.verticalScrollBar().sizeHint().width(), hint.height()
        )

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)


def fit_to_screen(dialog: QDialog) -> None:
    """Size ``dialog`` to its content, at most its screen's available area, and keep it on it."""
    # The content knows its size only once shown; the layouts must ask again.
    for area in dialog.findChildren(ContentScrollArea):
        area.updateGeometry()
    layout = dialog.layout()
    if layout is not None:
        layout.invalidate()
        layout.activate()
    available = dialog.screen().availableGeometry()
    # The window frame (title bar, borders) is known once the dialog is shown.
    frame = dialog.frameGeometry().size() - dialog.size()
    hint = dialog.sizeHint()
    width = min(hint.width(), available.width() - frame.width())
    height = min(hint.height(), available.height() - frame.height())
    dialog.resize(width, height)
    x = available.left() + max(0, (available.width() - width - frame.width()) // 2)
    y = available.top() + max(0, (available.height() - height - frame.height()) // 2)
    dialog.move(x, y)
