"""一覧の描画部分。Qt に触るのはここだけ。

Qt の役割は「渡された行を描く」「入力を返す」に限定する。
並び順や表示文字列の判断は model.py が持っているので、ここには書かない。
"""

import os

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QFileInfo,
    QMimeData,
    QModelIndex,
    QPoint,
    QRect,
    QSize,
    QUrl,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QDrag, QIcon, QImage, QMouseEvent, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLabel,
    QFileIconProvider,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListView,
    QMenu,
    QStackedWidget,
    QToolButton,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QTabBar,
    QTreeView,
    QWidget,
)

import model as core
import osops
import theme
import thumbs
import winframe

COL_NAME, COL_SIZE, COL_TYPE, COL_DATE, COL_ATTR = 0, 1, 2, 3, 4
HEADERS = ("名前", "サイズ", "種類", "更新日時", "属性")

# 列ヘッダのクリックで使う並び替えキー。
# 種類は表示名ではなく拡張子で並べる（同じ種類は必ず隣り合うので実用上は同じ）。
SORT_KEYS = {
    COL_NAME: "name",
    COL_SIZE: "size",
    COL_TYPE: "ext",
    COL_DATE: "mtime",
    COL_ATTR: "attr",
}


TAB_MIME = "application/x-filer-tab"
TAB_TITLE_MIME = "application/x-filer-tab-title"
# 引き出し中に見せる窓の絵の濃さ
PREVIEW_OPACITY = 0.75

# タブバーからこれだけ縦に離れたら「引き剥がし」とみなす。
# 横方向の移動は並べ替えなので、縦だけを見る。
TEAR_MARGIN = 24


def _mime_title(event):
    data = event.mimeData().data(TAB_TITLE_MIME)
    return bytes(data).decode("utf-8", "replace") if data else ""


class TearSession:
    """タブを引き出している間の見た目の担当。

    - 一枚だけの窓（最大化でない）は、窓そのものをカーソルに追従させる。
    - 複数枚の窓は、窓の絵を原寸で浮かべて追従させる。
    - 他の窓のタブバーの上に来たら、追従物を隠す。受け側がタブを差し込んだ形で見せる。
    """

    active = None

    def __init__(self, win, grab_global, pixmap=None):
        self.win = win
        self.pixmap = pixmap
        self.moves_window = pixmap is None
        geo = win.frameGeometry()
        if self.moves_window:
            self.offset = grab_global - geo.topLeft()
            self.follower = win
            win.setWindowOpacity(PREVIEW_OPACITY)
            winframe.set_click_through(win, True)
        else:
            self.offset = win.mapFromGlobal(grab_global)
            self.follower = QLabel(None)
            self.follower.setWindowFlags(
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.follower.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.follower.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.follower.setPixmap(pixmap)
            self.follower.resize(int(pixmap.width() / pixmap.devicePixelRatio()),
                                 int(pixmap.height() / pixmap.devicePixelRatio()))
        self._over = 0
        self._hidden = False
        self.timer = QTimer()
        self.timer.setInterval(8)
        self.timer.timeout.connect(self._follow)
        TearSession.active = self
        self._follow()
        if not self.moves_window:
            self.follower.show()
        self.timer.start()

    def _follow(self):
        self.follower.move(QCursor.pos() - self.offset)

    def over_target(self, on):
        """他のタブバーの上に来た（True）／離れた（False）。離れる側は一拍おいて確かめる。"""
        self._over += 1
        if on:
            self._set_hidden(True)
            return
        gen = self._over
        QTimer.singleShot(0, lambda: self._set_hidden(False) if gen == self._over else None)

    def _set_hidden(self, hidden):
        if hidden == self._hidden:
            return
        self._hidden = hidden
        if self.moves_window:
            self.win.setWindowOpacity(0.0 if hidden else PREVIEW_OPACITY)
        else:
            self.follower.setVisible(not hidden)

    def finish(self):
        self.timer.stop()
        if self.moves_window:
            winframe.set_click_through(self.win, False)
            self.win.setWindowOpacity(1.0)
        else:
            self.follower.hide()
            self.follower.deleteLater()
        if TearSession.active is self:
            TearSession.active = None


def _tab_drag_over(on):
    if TearSession.active:
        TearSession.active.over_target(on)


class DropTitleBar(QWidget):
    """タイトルバー全域でタブを受ける。

    タブバーの細い帯だけを狙わせるのは酷なので、上端の帯ならどこでも受理する。
    タブバーの上に落ちた場合は、そちらが先に受け取って挿し込み位置まで決める。
    """

    def __init__(self, parent=None, object_name="TitleBar"):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAcceptDrops(True)
        self.adopt_tab = None  # (key, index) index が -1 なら末尾
        self.preview_tab = None  # (title, index) 差し込んだ形を見せる
        self.clear_preview = None

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(TAB_MIME) and self.adopt_tab:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            _tab_drag_over(True)
            if self.preview_tab:
                self.preview_tab(_mime_title(event), -1)
            return
        event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dragLeaveEvent(self, event):
        _tab_drag_over(False)
        if self.clear_preview:
            self.clear_preview()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        data = event.mimeData().data(TAB_MIME)
        if not data or not self.adopt_tab:
            event.ignore()
            return
        if self.clear_preview:
            self.clear_preview(now=True)
        self.adopt_tab(bytes(data).decode(), -1)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()


class TabBar(QTabBar):
    """タブの並び。中クリックで閉じ、外へ引き出すと別ウィンドウになる。

    窓をまたぐ移動は Qt のドラッグ＆ドロップに乗せる。
    受け側のタブバーが受理すればそちらへ移り、誰も受けなければ新しい窓になる。

    使う側は take_tab / adopt_tab / spawn_window を差してから使うこと。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Tabs")
        self.setAcceptDrops(True)
        self._press_index = -1
        self._tearing = False
        self._grab_global = QPoint()
        self._ph_index = -1   # 他の窓から来るタブの仮置き（見せるだけ）
        self._ph_gen = 0
        # 差し込み口。main 側がタブの中身を知っているので、そちらに任せる。
        self.take_tab = None      # (index) -> key   タブを取り外して控えを返す
        self.adopt_tab = None     # (key, index)     控えを受け取って差し込む
        self.spawn_window = None  # (key, global_pos) 新しい窓にする
        self.peek_tab = None      # (index) -> key   取り外さずに控えだけ作る（窓ごと移すとき）
        self.forget_tab = None    # (key)            使わなかった控えを捨てる
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setExpanding(False)
        self.setDocumentMode(True)
        self.setDrawBase(False)
        self.setElideMode(Qt.TextElideMode.ElideRight)
        self.setUsesScrollButtons(True)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            idx = self.tabAt(event.position().toPoint())
            if idx >= 0:
                self.tabCloseRequested.emit(idx)
                return
        self._press_index = -1
        self._tearing = False
        super().mouseReleaseEvent(event)

    # --- 引き剥がし ---------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_index = self.tabAt(event.position().toPoint())
            # 掴んだ場所。窓の絵はここを持って動かす。
            self._grab_global = event.globalPosition().toPoint()
            self._tearing = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._should_tear(event):
            self._start_tear(event)
            return
        super().mouseMoveEvent(event)

    def _should_tear(self, event):
        if self._tearing or self._press_index < 0:
            return False
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return False
        if self.count() < 1 or self.take_tab is None:
            return False
        y = event.position().toPoint().y()
        return y < -TEAR_MARGIN or y > self.height() + TEAR_MARGIN

    def _window_preview(self):
        """引き出し中に持たせる絵。窓を原寸のまま、下の画面が透ける程度に薄くして使う。"""
        win = self.window()
        shot = win.grab()
        if shot.isNull():
            return self.grab(self.tabRect(max(self.currentIndex(), 0)))
        dpr = shot.devicePixelRatio() or 1.0
        out = QPixmap(shot.size())
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setOpacity(PREVIEW_OPACITY)
        p.drawPixmap(0, 0, shot)
        p.setOpacity(1.0)
        p.setPen(QColor(0, 0, 0, 160))
        p.drawRect(0, 0, int(shot.width() / dpr) - 1, int(shot.height() / dpr) - 1)
        p.end()
        return out

    def _start_tear(self, event):
        self._tearing = True
        index = self._press_index
        self._press_index = -1
        win = self.window()
        title = self.tabText(index)

        # 一枚だけの窓は、窓ごと動かす。タブは取り外さない（中身を空にしない）。
        whole = (
            self.count() == 1
            and self.peek_tab is not None
            and not win.isMaximized()
            and not win.isFullScreen()
        )
        # 見た目用の絵は取り外す前に取る。
        pixmap = None if whole else self._window_preview()

        # QTabBar 内部の並べ替え状態を終わらせる。放置すると掴んだままになる。
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            event.position(),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        super().mouseReleaseEvent(release)

        key = self.peek_tab(index) if whole else self.take_tab(index)
        mime = QMimeData()
        mime.setData(TAB_MIME, key.encode())
        mime.setData(TAB_TITLE_MIME, title.encode("utf-8"))

        # 見せるのは TearSession が担当するので、QDrag の絵は空にする。
        blank = QPixmap(1, 1)
        blank.fill(Qt.GlobalColor.transparent)
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(blank)
        session = TearSession(win, self._grab_global, pixmap)
        try:
            result = drag.exec(Qt.DropAction.MoveAction)
        finally:
            session.finish()

        if result == Qt.DropAction.MoveAction:
            if self.count() == 0 or whole:
                # 空になった窓（窓ごと移した窓）は畳む。今のイベント処理が終わってから消すこと
                # （処理の途中で自分を消すと落ちる）。
                QTimer.singleShot(0, win.close)
            return

        # 誰も受け取らなかった場合
        if whole:
            if self.forget_tab:
                self.forget_tab(key)  # 窓はいま動かした場所に居続ける
        elif self.count() == 0 and self.adopt_tab:
            self.adopt_tab(key, 0)  # 最後の一枚だったので元に戻す
        elif self.spawn_window:
            self.spawn_window(key, QCursor.pos())

    # --- 受け入れ -----------------------------------------------------------
    def _drop_index(self, pos):
        """タブの無い場所なら末尾。仮置きのタブがある分は数えない。"""
        real = self.count() - (1 if self._ph_index >= 0 else 0)
        j = self.tabAt(pos)
        if j < 0:
            return real
        if self._ph_index >= 0 and j > self._ph_index:
            j -= 1
        return j

    def show_placeholder(self, title, index):
        """他の窓から来たタブを、差し込んだ形で見せる。本物のタブにはしない。"""
        self._ph_gen += 1
        if index < 0:
            index = self.count() - (1 if self._ph_index >= 0 else 0)
        if index == self._ph_index:
            return
        # 本物のタブと食い違うので、通知は出さない（main の _tabs とは無関係の見せ物）
        self.blockSignals(True)
        try:
            if self._ph_index >= 0:
                self.removeTab(self._ph_index)
                self._ph_index = -1
            index = max(0, min(index, self.count()))
            self.insertTab(index, title or "…")
            self.setTabButton(index, QTabBar.ButtonPosition.RightSide, None)
            self._ph_index = index
        finally:
            self.blockSignals(False)

    def hide_placeholder(self, now=False):
        self._ph_gen += 1
        gen = self._ph_gen
        if now:
            self._remove_placeholder()
        else:
            # 親のタイトルバーとの間を行き来する一瞬で消えないよう、一拍おく
            QTimer.singleShot(0, lambda: self._remove_placeholder() if gen == self._ph_gen else None)

    def _remove_placeholder(self):
        if self._ph_index < 0:
            return
        self.blockSignals(True)
        try:
            self.removeTab(self._ph_index)
            self._ph_index = -1
        finally:
            self.blockSignals(False)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(TAB_MIME) and self.adopt_tab:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            _tab_drag_over(True)
            self.show_placeholder(_mime_title(event), self._drop_index(event.position().toPoint()))
            return
        event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(TAB_MIME):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            _tab_drag_over(True)
            self.show_placeholder(_mime_title(event), self._drop_index(event.position().toPoint()))
            return
        event.ignore()

    def dragLeaveEvent(self, event):
        _tab_drag_over(False)
        self.hide_placeholder()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        data = event.mimeData().data(TAB_MIME)
        if not data or not self.adopt_tab:
            event.ignore()
            return
        index = self._ph_index if self._ph_index >= 0 else self._drop_index(event.position().toPoint())
        self.hide_placeholder(now=True)
        self.adopt_tab(bytes(data).decode(), index)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()


def split_path(path):
    """パスを (表示名, そこまでのパス) の並びにする。先頭はドライブ（UNC なら \\\\サーバー\\共有）。"""
    path = os.path.abspath(path)
    drive, rest = os.path.splitdrive(path)
    root = (drive + os.sep) if drive else os.sep
    parts = [(drive or os.sep, root)]
    cur = root
    for name in rest.split(os.sep):
        if name:
            cur = os.path.join(cur, name)
            parts.append((name, cur))
    return parts


def child_dirs(path, limit=400):
    """直下のフォルダー名を並べる。読めなければ空。隠し・システムは出さない。"""
    names = []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if not e.is_dir():
                        continue
                    attrs = getattr(e.stat(), "st_file_attributes", 0)
                    if attrs & 0x2 or attrs & 0x4:  # hidden / system
                        continue
                except OSError:
                    continue
                names.append(e.name)
    except OSError:
        return []
    names.sort(key=str.casefold)
    return names[:limit]


class _CrumbButton(QToolButton):
    """文字ぴったりの幅のボタン。

    QToolButton は Qt のスタイルが左右に余白を足すので、そのままだと階層の間が間延びする。
    余白は QSS の padding と枠で足りるので、ここでは文字幅に pad だけ足した大きさを返す。
    """

    middleClicked = Signal()

    def __init__(self, text, name, pad, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setObjectName(name)
        self._pad = pad

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and self.rect().contains(event.position().toPoint()):
            self.middleClicked.emit()
            return
        super().mouseReleaseEvent(event)

    def sizeHint(self):
        base = super().sizeHint()
        shown = self.text().replace("&&", "&")
        return QSize(self.fontMetrics().horizontalAdvance(shown) + self._pad, base.height())

    def minimumSizeHint(self):
        return self.sizeHint()


class BreadcrumbBar(QWidget):
    """Explorer のパンくず。各階層を押すとそこへ移り、› を押すと下のフォルダーを選べる。

    余白を押すと editRequested（文字入力に切り替える）。
    幅が足りないときは左側の階層を「…」にまとめる。
    """

    pathChosen = Signal(str)
    pathChosenNewTab = Signal(str)  # Ctrl+クリックと中クリック
    pathContext = Signal(str, QPoint)  # 右クリック（その階層のパスと、画面上の位置）
    editRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Crumbs")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._parts = []
        self._items = []  # (seg, sep)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 1, 3, 1)
        lay.setSpacing(0)
        self._lay = lay
        self._more = QToolButton(text="…", objectName="CrumbMore")
        self._more.setAutoRaise(True)
        self._more.clicked.connect(self._show_hidden_menu)
        self._more.hide()
        lay.addWidget(self._more)
        lay.addStretch(1)
        self._first_visible = 0

    def set_path(self, path):
        parts = split_path(path) if path else []
        if parts == self._parts:
            return
        self._parts = parts
        for seg, sep in self._items:
            seg.deleteLater()
            sep.deleteLater()
        self._items = []
        for i, (label, full) in enumerate(parts):
            seg = _CrumbButton(label.replace("&", "&&"), "CrumbSeg", 8)
            seg.setAutoRaise(True)
            seg.setToolTip(full)
            seg.clicked.connect(lambda _=False, f=full: self._chosen(f))
            seg.middleClicked.connect(lambda f=full: self.pathChosenNewTab.emit(f))
            seg.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            seg.customContextMenuRequested.connect(
                lambda pos, f=full, b=seg: self.pathContext.emit(f, b.mapToGlobal(pos)))
            sep = _CrumbButton("›", "CrumbSep", 6)
            sep.setAutoRaise(True)
            sep.clicked.connect(lambda _=False, i=i, b=sep: self._show_children(i, b))
            self._lay.insertWidget(self._lay.count() - 1, seg)
            self._lay.insertWidget(self._lay.count() - 1, sep)
            self._items.append((seg, sep))
        self._fit()

    def _chosen(self, path):
        if QApplication.keyboardModifiers() == Qt.KeyboardModifier.ControlModifier:
            self.pathChosenNewTab.emit(path)
        else:
            self.pathChosen.emit(path)

    # --- 幅に収める ---------------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        if not self._items:
            return
        for seg, sep in self._items:
            seg.show()
            sep.show()
        self._more.hide()
        margins = self._lay.contentsMargins()
        avail = self.width() - margins.left() - margins.right()
        widths = [seg.sizeHint().width() + sep.sizeHint().width() for seg, sep in self._items]
        total = sum(widths)
        start = 0
        more_w = self._more.sizeHint().width()
        while total + (more_w if start else 0) > avail and start < len(self._items) - 1:
            total -= widths[start]
            seg, sep = self._items[start]
            seg.hide()
            sep.hide()
            start += 1
            if start == 1:
                total += more_w
        self._first_visible = start
        self._more.setVisible(start > 0)

    # --- メニュー -----------------------------------------------------------
    def _show_hidden_menu(self):
        menu = QMenu(self)
        for label, full in self._parts[: self._first_visible]:
            menu.addAction(label, lambda f=full: self.pathChosen.emit(f))
        menu.exec(self._more.mapToGlobal(QPoint(0, self._more.height())))

    def _show_children(self, index, button):
        base = self._parts[index][1]
        nxt = self._parts[index + 1][0] if index + 1 < len(self._parts) else None
        menu = QMenu(self)
        names = child_dirs(base)
        if not names:
            menu.addAction("（フォルダーはありません）").setEnabled(False)
        for name in names:
            act = menu.addAction(name.replace("&", "&&"))
            if name == nxt:
                f = act.font()
                f.setBold(True)
                act.setFont(f)
            act.triggered.connect(lambda _=False, n=name: self.pathChosen.emit(os.path.join(base, n)))
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editRequested.emit()
            return
        if event.button() == Qt.MouseButton.RightButton and self._parts:
            # 余白の右クリックは、いまのフォルダ（一番右の階層）として扱う
            self.pathContext.emit(self._parts[-1][1], event.globalPosition().toPoint())
            return
        super().mousePressEvent(event)


class AddressBar(QStackedWidget):
    """普段はパンくず、押すか Ctrl+E で文字入力に切り替わるアドレス欄。

    edit は文字入力のほう。外からは今までどおり QLineEdit として扱える。
    """

    pathChosen = Signal(str)
    pathChosenNewTab = Signal(str)
    pathContext = Signal(str, QPoint)
    editStarted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ""
        self.crumbs = BreadcrumbBar()
        self.edit = QLineEdit(objectName="Address")
        self.addWidget(self.crumbs)
        self.addWidget(self.edit)
        self.crumbs.pathChosen.connect(self.pathChosen)
        self.crumbs.pathChosenNewTab.connect(self.pathChosenNewTab)
        self.crumbs.pathContext.connect(self.pathContext)
        self.crumbs.editRequested.connect(self.begin_edit)
        self.edit.installEventFilter(self)

    def editing(self):
        return self.currentWidget() is self.edit

    def set_path(self, path):
        self._path = path
        self.crumbs.set_path(path)
        if not self.editing():
            self.edit.setText(path)

    def begin_edit(self):
        self.setCurrentWidget(self.edit)
        self.edit.setText(self._path)
        self.edit.setFocus()
        self.edit.selectAll()
        self.editStarted.emit()

    def end_edit(self):
        self.setCurrentWidget(self.crumbs)
        self.edit.setText(self._path)

    def eventFilter(self, obj, event):
        if obj is self.edit:
            t = event.type()
            if t == QEvent.Type.FocusOut and event.reason() not in (
                Qt.FocusReason.PopupFocusReason,
                Qt.FocusReason.ActiveWindowFocusReason,
            ):
                QTimer.singleShot(0, self.end_edit)
            elif t == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.end_edit()
                return True
        return super().eventFilter(obj, event)


class IconSource:
    """Explorer と同じアイコンを引く。中身は Windows のシェル問い合わせ。

    一件ずつ問い合わせると遅いので拡張子ごとに覚える。
    ただし実行ファイルやショートカットは1つ1つ絵が違うので、都度引く。
    """

    # 中身ごとに固有のアイコンを持つもの。キャッシュすると全部同じ絵になってしまう。
    PER_FILE = {".exe", ".lnk", ".ico", ".msi", ".scr", ".cpl", ".url", ".appref-ms"}

    def __init__(self):
        self._provider = QFileIconProvider()
        self._by_ext = {}
        self._type_by_ext = {}
        self._dir_type = osops.type_name(os.sep, is_dir=True) or "フォルダー"
        self._file = self._provider.icon(QFileIconProvider.IconType.File)
        self._px = 32          # いま描く大きさ。フォルダも、ファイルも、同じ大きさの絵を使う
        self._folder = self._make_folder()

    def set_target(self, px):
        """アイコン表示の大きさに合わせて、絵を引き直す。変わったら True（描き直しが要る）。

        フォルダ（Qt が大きい絵を持っている）とファイル（シェルの 32px 一枚）で、
        拡大したときに大きさが食い違わないよう、全部を同じ大きさで引く。
        """
        px = max(16, int(px))
        if px == self._px:
            return False
        self._px = px
        self._by_ext.clear()
        self._folder = self._make_folder()
        return True

    def _make_folder(self):
        # 普通のフォルダを 1 つ引いて、全部のフォルダに使う（中身ごとの絵は引かない）
        import tempfile
        icon = self._shell_icon(tempfile.gettempdir(), self._px)
        return icon if icon is not None else self._provider.icon(QFileIconProvider.IconType.Folder)

    def for_entry(self, e):
        if e.is_dir:
            return self._folder
        ext = e.ext
        if ext in self.PER_FILE:
            return self._lookup(e.path) or self._file
        icon = self._by_ext.get(ext)
        if icon is None:
            icon = self._lookup(e.path) or self._file
            self._by_ext[ext] = icon
        return icon

    def folder_icon(self):
        """汎用のフォルダの絵。つながっていない場所（NAS など）にも使える（シェルに問い合わせない）。"""
        return self._folder

    def for_path(self, path):
        """サイドバー用。項目数が少ないので毎回引いてよい。小さく使うので 32px で引く。"""
        return self._lookup(path, 32) or self._folder

    def type_for(self, e):
        """「PDF ファイル」等の種類名。Explorer の「種類」列と同じ出所。"""
        if e.is_dir:
            return self._dir_type
        ext = e.ext
        name = self._type_by_ext.get(ext)
        if name is None:
            name = osops.type_name(e.path) or self._provider.type(QFileInfo(e.path))
            if not name:
                name = f"{ext[1:].upper()} ファイル" if ext else "ファイル"
            self._type_by_ext[ext] = name
        return name

    def _lookup(self, path, px=None):
        # まず Explorer と同じ出所（実ファイルへのシェル問い合わせ）。
        # Qt の標準プロバイダは、アプリ固有の拡張子を汎用アイコンにしてしまう。
        icon = self._shell_icon(path, px or self._px)
        if icon is not None:
            return icon
        icon = self._provider.icon(QFileInfo(path))
        return None if icon.isNull() else icon

    @staticmethod
    def _shell_icon(path, px=32):
        """px の大きさの絵を返す。シェルの 32 / 48 / 256 のうち、足りる一番近い大きさで引いて縮める。"""
        native = 32 if px <= 32 else 48 if px <= 48 else 256
        data = None
        for n in (native, 48, 32):
            if n > native:
                continue
            data = osops.shell_icon_bgra(path, n)
            if data is None:
                return None
            # 大きい絵を持たないアイコンは、枠の左上に小さく置かれて返る（下半分が空）。
            # その場合は、一つ小さい版を引いて拡大する。
            if n == 32 or any(data[(n // 2) * n * 4 + 3::4]):
                native = n
                break
        image = QImage(data, native, native, native * 4, QImage.Format.Format_ARGB32).copy()
        if native != px and px >= 16:
            image = image.scaled(px, px, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        return QIcon(QPixmap.fromImage(image))


class FileTableModel(QAbstractTableModel):
    # 名前の編集が確定したときに飛ぶ。実際の改名は main 側で行う。
    # モデルにファイル操作をさせないこと（判断の置き場所を一つに保つため）。
    rename_requested = Signal(object, str)

    def __init__(self, palette_name=theme.DEFAULT_THEME, parent=None):
        super().__init__(parent)
        self._all = []        # 読み込んだ全件
        self._rows = []       # 絞り込み後の表示対象
        self._filter = ""
        self._sort_key = "name"
        self._reverse = False
        self._dirs_first = True
        self.skipped = 0
        # 切り取り中のパス。薄く描くためだけに使う。ファイルには何の印も付かない。
        self._cut = set()
        # アイコンはテーマ切り替えで消さないよう、set_palette からは触らないこと。
        self.icons = IconSource()
        # サムネイルは大きいアイコン表示のときだけ。0 なら使わない。
        self.thumb_box = 0
        self.thumbs = thumbs.ThumbnailCache(self)
        self.thumbs.ready.connect(self._thumb_ready)
        self.set_palette(palette_name)

    # --- 見た目 ---
    def set_palette(self, name):
        p = theme.PALETTES[name]
        self._dim = QColor(p["row_dim"])
        cut = QColor(p["row_dim"])
        cut.setAlpha(120)  # さらに薄く。切り取り中であることが一目で分かる程度に。
        self._cut_color = cut

    # --- 中身の入れ替え ---
    def load(self, entries, skipped=0):
        # 場所が変わったので、走っている生成の結果はもう要らない
        self.thumbs.invalidate()
        self.beginResetModel()
        self._all = entries
        self.skipped = skipped
        self._apply()
        self.endResetModel()

    def set_filter(self, text):
        self.beginResetModel()
        self._filter = text.strip().lower()
        self._apply()
        self.endResetModel()

    def set_sort(self, key, reverse):
        self.beginResetModel()
        self._sort_key, self._reverse = key, reverse
        self._apply()
        self.endResetModel()

    def set_dirs_first(self, on):
        """False ならフォルダもファイルも区別せず、並べ替えの列だけで並べる。"""
        if on == self._dirs_first:
            return
        self.beginResetModel()
        self._dirs_first = on
        self._apply()
        self.endResetModel()

    def _apply(self):
        rows = self._all
        if self._filter:
            rows = [e for e in rows if self._filter in e.name.lower()]
        self._rows = core.sort_entries(
            rows, self._sort_key, self._reverse, self._dirs_first)

    def set_thumb_box(self, box):
        """サムネイルの一辺。0 で無効。切り替えたら描き直す。"""
        if box == self.thumb_box:
            return
        self.thumb_box = box
        self._redraw_icons()

    def _thumb_ready(self, path):
        """出来たものだけ差し替える。全体を作り直さない。"""
        key = os.path.normcase(path)
        for row, e in enumerate(self._rows):
            if os.path.normcase(e.path) == key:
                idx = self.index(row, COL_NAME)
                self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])
                return

    def _redraw_icons(self):
        if not self.rowCount():
            return
        top = self.index(0, COL_NAME)
        bottom = self.index(self.rowCount() - 1, COL_NAME)
        self.dataChanged.emit(top, bottom, [Qt.ItemDataRole.DecorationRole])

    def set_cut(self, paths):
        self._cut = {os.path.normcase(p) for p in paths}
        if self.rowCount():
            top = self.index(0, 0)
            bottom = self.index(self.rowCount() - 1, self.columnCount() - 1)
            self.dataChanged.emit(top, bottom, [Qt.ItemDataRole.ForegroundRole])

    def is_cut(self, entry):
        return os.path.normcase(entry.path) in self._cut

    def entry(self, row):
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    # --- Qt から呼ばれる ---
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section]
        # 値と見出しの寄せは揃える（揃っていないと安っぽく見える）
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if section == COL_SIZE:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if section == COL_ATTR:
                return int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and section == COL_ATTR:
            return "R=読取専用 A=アーカイブ H=隠し S=システム\nC=圧縮 E=暗号化 L=リンク O=クラウドのみ"
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        e = self._rows[index.row()]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_NAME:
                return e.name
            if col == COL_SIZE:
                return core.format_size(e.size)
            if col == COL_TYPE:
                return self.icons.type_for(e)
            if col == COL_ATTR:
                return core.attr_letters(e.attrs)
            return core.format_mtime(e.mtime)

        if role == Qt.ItemDataRole.DecorationRole and col == COL_NAME:
            # ここが呼ばれるのは画面に映る行だけ。先読みは自然と起きない。
            if self.thumb_box:
                thumb = self.thumbs.get(e, self.thumb_box)
                if thumb is not None:
                    return thumb
            # 出来るまでは種類アイコンを出す。空白にすると落ち着かないので。
            return self.icons.for_entry(e)

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col == COL_SIZE:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if col == COL_ATTR:
                return int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.ForegroundRole:
            # 切り取り中は全列を薄く。貼り付けるまで実体は元の場所にある。
            if self.is_cut(e):
                return self._cut_color
            if col != COL_NAME:
                return self._dim

        if role == Qt.ItemDataRole.EditRole and col == COL_NAME:
            return e.name

        if role == Qt.ItemDataRole.ToolTipRole and e.placeholder:
            return "クラウド上のみに存在します（開くと同期が走ります）"

        return None

    def flags(self, index):
        base = super().flags(index)
        if not index.isValid():
            return base
        base |= Qt.ItemFlag.ItemIsDragEnabled
        if index.column() == COL_NAME:
            base |= Qt.ItemFlag.ItemIsEditable
        return base

    # --- 持ち出し -----------------------------------------------------------
    # これがあると Explorer や他のアプリへそのままドラッグして渡せる。
    def mimeTypes(self):
        return ["text/uri-list"]

    def supportedDragActions(self):
        return Qt.DropAction.MoveAction | Qt.DropAction.CopyAction

    def mimeData(self, indexes):
        rows = sorted({i.row() for i in indexes if i.isValid()})
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self._rows[r].path) for r in rows])
        return mime

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or index.column() != COL_NAME:
            return False
        e = self._rows[index.row()]
        new_name = str(value).strip()
        if not new_name or new_name == e.name:
            return False
        self.rename_requested.emit(e, new_name)
        return False  # 実際の反映は改名の成否を見てから再読み込みで行う


class NameEditDelegate(QStyledItemDelegate):
    """名前を編集するとき、拡張子を除いた部分だけ選択しておく。

    Explorer と同じ挙動。体に染み付いているので、違うと地味に効く。
    """

    def setEditorData(self, editor, index):
        super().setEditorData(editor, index)
        text = editor.text() if hasattr(editor, "text") else ""
        stem = os.path.splitext(text)[0]
        if stem and stem != text:
            editor.setSelection(0, len(stem))


_BREAK_AFTER = " -_.)]"   # ここの直後で折り返せるなら優先する


def wrap_name(text, fm, width, max_lines):
    """名前を width に収まる行に割る。単語の切れ目が無ければ文字の途中でも割る。

    max_lines を超える分は最終行の真ん中を省略する（一覧と同じく拡張子を残すため）。
    """
    lines, rest = [], text
    while rest and len(lines) < max_lines:
        if fm.horizontalAdvance(rest) <= width:
            lines.append(rest)
            rest = ""
            break
        if len(lines) == max_lines - 1:
            lines.append(fm.elidedText(rest, Qt.TextElideMode.ElideMiddle, width))
            rest = ""
            break
        # 入る最長の頭を探し、その中で最後の切れ目があればそこで割る
        n = 1
        while n < len(rest) and fm.horizontalAdvance(rest[:n + 1]) <= width:
            n += 1
        cut = max((i + 1 for i in range(n) if rest[i] in _BREAK_AFTER), default=0)
        cut = cut if cut > n // 2 else n
        lines.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    return lines


class IconNameDelegate(NameEditDelegate):
    """アイコン表示の名前を折り返して描く。省略しない（行数の上限を超えた分だけ省略）。

    描画そのものは Qt に任せ、渡す文字列に改行を入れるだけにする。
    選択色などはスタイルシートがそのまま効く。
    """

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        view = self.parent()
        width = view.gridSize().width() - theme.ICON_TEXT_MARGIN
        lines = wrap_name(option.text, option.fontMetrics, width, view.text_lines)
        option.text = "\n".join(lines)
        # 升目の高さは「一番長い名前の行数」に合わせてある。文字欄を上下中央にすると、
        # 短い名前ほどアイコンから離れて見えるので、アイコンの真下から始める（上揃え）。
        option.displayAlignment = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop

    def sizeHint(self, option, index):
        view = self.parent()
        grid = view.gridSize()
        return QSize(grid.width() - theme.ICON_SPACING * 2, grid.height() - theme.ICON_SPACING * 2)

    # --- 名前の位置を、アイコンに半行ぶん寄せる ----------------------------------
    # Qt は、アイコンと名前の間に、余白（文字の余白 + padding）を固定で入れる。
    # スタイルシートでは、ここだけを詰められないので、名前だけを自前で描く。
    # 背景・アイコン・選択の枠は、これまでどおり Qt に描かせる。
    @staticmethod
    def pull(fm):
        """名前を上へ寄せる量(px)。行の高さの半分。"""
        return fm.lineSpacing() // 2

    def _text_rect(self, opt, widget):
        style = widget.style() if widget else QApplication.style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, opt, widget) + 1
        rect = rect.adjusted(margin, 0, -margin, 0)
        # 起点は、アイコンの下端。Qt が決める文字欄の位置は、アイコンが大きいと、アイコンの裏に
        # 回り込むことがあるので、そこから半行ぶん寄せるのではなく、アイコンの下端から数える。
        # 隙間は、Qt の既定の隙間から半行ぶん詰めた値。ただし、アイコンの下端より上には行かない。
        icon = QRect(opt.rect.left(), opt.rect.top(), opt.rect.width(), opt.rect.height())
        deco = style.subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, opt, widget)
        bottom = deco.bottom() if deco.isValid() else icon.top() + opt.decorationSize.height()
        bottom = min(bottom, icon.top() + opt.decorationSize.height() + 4)
        gap = max(1, rect.top() - bottom - self.pull(opt.fontMetrics))
        rect.moveTop(bottom + gap)
        return rect

    def _text_color(self, opt, index):
        """名前の色。スタイルシートで決めた色は、Qt のパレットには入っていない（暗いテーマだと
        黒い文字になって、背景に溶けて見えなくなる）ので、テーマの色表から直接取る。
        切り取り中・隠しファイルは、モデルが薄い色を返すので、それを優先する。"""
        fg = index.data(Qt.ItemDataRole.ForegroundRole)
        if fg is not None:
            color = QColor(fg) if not hasattr(fg, "color") else fg.color()
            if color.isValid():
                return color
        p = theme.PALETTES[getattr(self.parent(), "palette_name", theme.DEFAULT_THEME)]
        if not (opt.state & QStyle.StateFlag.State_Selected):
            return QColor(p["row_text"])
        active = bool(opt.state & QStyle.StateFlag.State_Active)
        return QColor(p["sel_text"] if active else p["sel_inactive_text"])

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = option.widget
        style = widget.style() if widget else QApplication.style()
        text = opt.text
        bare = QStyleOptionViewItem(opt)
        bare.text = ""
        bare.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDisplay
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, bare, painter, widget)

        painter.save()
        painter.setFont(opt.font)
        painter.setPen(self._text_color(opt, index))
        rect = self._text_rect(opt, widget)
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop), text)
        painter.restore()
        if hasattr(self.parent(), "text_rects"):
            self.parent().text_rects[index.row()] = rect   # 全部表示の重ね描きが使う

    def updateEditorGeometry(self, editor, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        rect = self._text_rect(opt, option.widget)
        rect.setHeight(max(rect.height(), opt.fontMetrics.lineSpacing() + 6))
        editor.setGeometry(rect)


class _NoIME:
    """日本語入力（IME）を受け付けない一覧にする。

    一覧の部品は、Qt が既定で IME を受け付け、フォーカスのたびに戻す。
    IME がオンだとキーが先に IME に渡って、ショートカットが取れなくなる。
    ここで「入力は受け付けない」と答え続ける（名前の編集の入力欄は別の部品なので、IME が使える）。
    """

    def inputMethodQuery(self, query):
        if query == Qt.InputMethodQuery.ImEnabled:
            return False
        return super().inputMethodQuery(query)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)


class FileView(_NoIME, QTreeView):
    """列つきの一覧。Explorer の詳細表示に相当する。"""

    def __init__(self, on_activate, on_back, on_middle=None,
                 on_drop=None, on_hover=None, parent=None):
        super().__init__(parent)
        self._on_activate = on_activate
        self._on_back = on_back
        self._on_middle = on_middle
        self._on_drop = on_drop
        self._on_hover = on_hover

        self.setObjectName("FileList")
        self.setRootIsDecorated(False)      # ツリーの三角を出さない＝ただの一覧にする
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSortingEnabled(False)       # 並び替えは自前で持つので Qt には任せない
        self.setAllColumnsShowFocus(True)
        # 末尾ではなく真ん中を省略する。
        # ファイル名は頭が同じで末尾で枝分かれすることが多く（_v2, _PANEL, 日付など）、
        # 末尾を削ると区別がつかなくなる。拡張子も常に見えるようにしておく。
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        # 編集は F2 と右クリックからだけ。うっかりクリックで名前が変わると事故になる。
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setItemDelegateForColumn(COL_NAME, NameEditDelegate(self))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        _setup_dnd(self)
        self.doubleClicked.connect(lambda idx: self._on_activate(idx.row()))

        header = self.header()
        header.setSectionsClickable(True)
        header.setStretchLastSection(False)
        header.setHighlightSections(False)

    def apply_metrics(self):
        header = self.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(60)

        # サイズと更新日時は中身の幅が決まっているので固定する。
        # 名前だけ余りを全部もらう。窓の幅を変えても自動で追従する。
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        for col, width in (
            (COL_SIZE, theme.COL_SIZE_WIDTH),
            (COL_TYPE, theme.COL_TYPE_WIDTH),
            (COL_DATE, theme.COL_DATE_WIDTH),
            (COL_ATTR, theme.COL_ATTR_WIDTH),
        ):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.setColumnWidth(col, width)
        self.setIndentation(0)

    def keyPressEvent(self, event):
        if _handled(self, event, self._on_activate, self._on_back):
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if _ctrl_click_handled(self, event, self._on_middle):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if _middle_handled(self, event, self._on_middle):
            return
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event):
        _dnd_enter(self, event, self._on_hover)

    def dragMoveEvent(self, event):
        _dnd_enter(self, event, self._on_hover)

    def dropEvent(self, event):
        _dnd_drop(self, event, self._on_drop)


class IconView(_NoIME, QListView):
    """アイコン表示。同じモデルの 0 列目だけを並べる。"""

    icon_size_changed = Signal(int)

    def __init__(self, on_activate, on_back, on_middle=None,
                 on_drop=None, on_hover=None, parent=None):
        super().__init__(parent)
        self._on_activate = on_activate
        self._on_back = on_back
        self._on_middle = on_middle
        self._on_drop = on_drop
        self._on_hover = on_hover
        self._size_step = theme.ICON_SIZES.index(theme.ICON_SIZE_DEFAULT)

        self.setObjectName("IconList")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)   # 並べ替えられて散らからないように
        self.setUniformItemSizes(True)
        # 名前は省略せず折り返す。升目の高さは、今のフォルダで一番長い名前に合わせる
        # （上限 theme.ICON_TEXT_MAX_LINES 行）。改行は IconNameDelegate が入れる。
        # 折り返しを有効にしておかないと、Qt が一行ぶんの高さしか取らず改行ごと省略する。
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setSpacing(theme.ICON_SPACING)
        self.text_lines = 1
        self.text_rects = {}       # 行番号 → 名前を描いた四角（IconNameDelegate が埋める）
        self._hover_row = -1
        self.setMouseTracking(True)
        self._apply_icon_size()
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setItemDelegate(IconNameDelegate(self))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        _setup_dnd(self)
        self.doubleClicked.connect(lambda idx: self._on_activate(idx.row()))

    def keyPressEvent(self, event):
        if _handled(self, event, self._on_activate, self._on_back):
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if _ctrl_click_handled(self, event, self._on_middle):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if _middle_handled(self, event, self._on_middle):
            return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        row = self.indexAt(event.position().toPoint()).row()
        if row != self._hover_row:
            self._hover_row = row
            self.viewport().update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._hover_row != -1:
            self._hover_row = -1
            self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        self._paint_full_names()

    def _paint_full_names(self):
        """省略された名前を、選択中かカーソルが乗っている間だけ、全部重ねて表示する。"""
        model = self.model()
        if model is None or not self.text_rects:
            return
        rows = []
        if self._hover_row >= 0:
            rows.append(self._hover_row)
        selected = [i.row() for i in self.selectionModel().selectedIndexes()]
        if len(selected) <= 4:      # たくさん選んだときは、重なって読めなくなるので出さない
            rows += [r for r in selected if r not in rows]
        if not rows:
            return
        fm = self.fontMetrics()
        text_w = self.gridSize().width() - theme.ICON_TEXT_MARGIN
        p = theme.PALETTES[getattr(self, "palette_name", theme.DEFAULT_THEME)]
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.font())
        for row in rows:
            rect = self.text_rects.get(row)
            if rect is None or not self.visualRect(model.index(row, 0)).isValid():
                continue
            name = model.index(row, 0).data(Qt.ItemDataRole.DisplayRole) or ""
            full = wrap_name(name, fm, text_w, theme.ICON_FULL_NAME_MAX_LINES)
            if full == wrap_name(name, fm, text_w, theme.ICON_TEXT_MAX_LINES):
                continue            # 省略されていないので、重ねる必要がない
            box = QRect(rect.left() - 3, rect.top() - 1, rect.width() + 6,
                        len(full) * fm.lineSpacing() + 4)
            selected_now = row in selected
            painter.setPen(QPen(QColor(p["row_dim"]), 1))
            painter.setBrush(QColor(p["sel_top"] if selected_now else p["row_bg"]))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(p["sel_text"] if selected_now else p["row_text"]))
            painter.drawText(QRect(rect.left(), rect.top(), rect.width(), box.height()),
                             int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                             "\n".join(full))
        painter.end()

    def dragEnterEvent(self, event):
        _dnd_enter(self, event, self._on_hover)

    def dragMoveEvent(self, event):
        _dnd_enter(self, event, self._on_hover)

    def dropEvent(self, event):
        _dnd_drop(self, event, self._on_drop)

    def wheelEvent(self, event):
        """Ctrl+ホイールで大きさを変える。Chrome の拡大縮小と同じ手つき。"""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            step = 1 if event.angleDelta().y() > 0 else -1
            self.step_icon_size(step)
            event.accept()
            return
        super().wheelEvent(event)

    def size_step(self):
        return self._size_step

    def set_size_step(self, step):
        """段を直接指定する（状態の復元用）。範囲外は端に丸める。"""
        step = max(0, min(len(theme.ICON_SIZES) - 1, step))
        if step != self._size_step:
            self._size_step = step
            self._apply_icon_size()
            self.icon_size_changed.emit(theme.ICON_SIZES[step])

    def step_icon_size(self, step):
        new = max(0, min(len(theme.ICON_SIZES) - 1, self._size_step + step))
        if new == self._size_step:
            return
        self._size_step = new
        self._apply_icon_size()
        self.icon_size_changed.emit(theme.ICON_SIZES[new])

    def setModel(self, model):
        super().setModel(model)
        for sig in (model.modelReset, model.layoutChanged, model.rowsInserted, model.rowsRemoved):
            sig.connect(self._apply_icon_size)

    def _apply_icon_size(self, *_):
        size = theme.ICON_SIZES[self._size_step]
        self.setIconSize(QSize(size, size))
        # 升目はアイコンに余白を足したもの。詰め具合は theme.py の ICON_PAD_* で決まる。
        # 名前が折り返す分だけ、行の高さを足す。
        width = max(size + theme.ICON_PAD_X, theme.ICON_CELL_MIN_WIDTH)
        fm = self.fontMetrics()
        need = 1
        model = self.model()
        if model is not None:
            text_w = width - theme.ICON_TEXT_MARGIN
            for row in range(model.rowCount()):
                name = model.index(row, 0).data(Qt.ItemDataRole.DisplayRole) or ""
                if fm.horizontalAdvance(name) > text_w:
                    need = max(need, len(wrap_name(name, fm, text_w, theme.ICON_TEXT_MAX_LINES)))
                    if need >= theme.ICON_TEXT_MAX_LINES:
                        break
        self.text_lines = need
        # 名前を半行ぶん上へ寄せたので、升目の高さも、同じ分だけ詰める
        height = size + theme.ICON_PAD_Y - IconNameDelegate.pull(fm)
        if need > 1 and model is not None and model.rowCount():
            # 文字欄の高さを Qt に実測させ、need 行ぶんに足りない分だけ升目を伸ばす。
            # 足りないと Qt が最後に入る行で残りをまとめて省略してしまう。
            height += max(0, need * fm.lineSpacing() - self._text_height(width, height))
        # 名前はアイコンの下端から数えて置く（IconNameDelegate._text_rect）ので、
        # その行数ぶんが、必ず升目に収まる高さにする。収まらないと、最終行が切れる。
        height = max(height, theme.ICON_SPACING * 2 + size + 5 + need * fm.lineSpacing() + 4)
        grid = QSize(width, height)
        if grid != self.gridSize():
            self.setGridSize(grid)
        self.viewport().update()

    def _text_height(self, width, height):
        """升目が width x height のとき、Qt が名前に割り当てる高さ。"""
        opt = QStyleOptionViewItem()
        opt.initFrom(self)
        opt.rect = QRect(0, 0, width - theme.ICON_SPACING * 2, height - theme.ICON_SPACING * 2)
        opt.decorationSize = self.iconSize()
        opt.decorationPosition = QStyleOptionViewItem.Position.Top
        opt.displayAlignment = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
        opt.features = QStyleOptionViewItem.ViewItemFeature.HasDisplay \
            | QStyleOptionViewItem.ViewItemFeature.HasDecoration \
            | QStyleOptionViewItem.ViewItemFeature.WrapText
        opt.text = "x"
        opt.icon = self.model().index(0, 0).data(Qt.ItemDataRole.DecorationRole) or opt.icon
        return self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, self).height()


def _setup_dnd(widget):
    """一覧・アイコン共通のドラッグ設定。

    既定は移動。Windows の「同じドライブなら移動、別なら複製」という
    見えない分岐は持ち込まない。Ctrl を押したときだけ複製にする。
    """
    widget.setDragEnabled(True)
    widget.setAcceptDrops(True)
    widget.setDropIndicatorShown(True)
    widget.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
    widget.setDefaultDropAction(Qt.DropAction.MoveAction)


def _drop_paths(mime):
    return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]


def _dnd_enter(widget, event, on_hover):
    if not event.mimeData().hasUrls():
        event.ignore()
        return
    copy = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
    row = widget.indexAt(event.position().toPoint()).row()
    if on_hover:
        on_hover(row, copy)
    event.setDropAction(
        Qt.DropAction.CopyAction if copy else Qt.DropAction.MoveAction
    )
    event.accept()


def _dnd_drop(widget, event, on_drop):
    paths = _drop_paths(event.mimeData())
    if not paths or not on_drop:
        event.ignore()
        return
    copy = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
    row = widget.indexAt(event.position().toPoint()).row()
    event.setDropAction(
        Qt.DropAction.CopyAction if copy else Qt.DropAction.MoveAction
    )
    event.accept()
    on_drop(paths, row, copy)


def _ctrl_click_handled(widget, event, on_middle) -> bool:
    """Ctrl+クリックでフォルダーを新しいタブへ。フォルダー以外は普通の複数選択に任せる。"""
    if event.button() != Qt.MouseButton.LeftButton or on_middle is None:
        return False
    if event.modifiers() != Qt.KeyboardModifier.ControlModifier:
        return False
    idx = widget.indexAt(event.position().toPoint())
    if not idx.isValid():
        return False
    return bool(on_middle(idx.row()))


def _middle_handled(widget, event, on_middle) -> bool:
    """中クリックで新しいタブ。ブラウザと同じ手つき。"""
    if event.button() != Qt.MouseButton.MiddleButton or on_middle is None:
        return False
    idx = widget.indexAt(event.position().toPoint())
    if not idx.isValid():
        return False
    on_middle(idx.row())
    return True


def _handled(widget, event, on_activate, on_back) -> bool:
    """Enter で開く / Backspace で上へ。両ビューで挙動を同じにするため共有する。"""
    key = event.key()
    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        idx = widget.currentIndex()
        if idx.isValid():
            on_activate(idx.row())
        return True
    if key == Qt.Key.Key_Backspace:
        on_back()
        return True
    return False
