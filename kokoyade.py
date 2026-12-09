"""ここやで～：外から「これだよ」と画面の部品を指し示し、選んだ答えに反応する。

Filer の窓の上に、クリックが通り抜ける透明な部品を重ねて、囲いと吹き出しを描く。
指せるのは、いま開いている一覧のファイル・フォルダと、サイドバーの項目。
表示だけで、ファイルにも設定にも触らない。

指したあとで作業者がファイルを選ぶと、選んだものを見て表示を変える。
  - 指したものと同じ     → 緑で「そうそれ～」
  - 指したものと違う     → 橙で「ちゃうで～」
  - 触ってはいけないもの → 赤で「あかんあかんあかん」（秘密鍵など。--danger で足せる）
選んでいる最中（指したものの一部だけ選んだとき）は、そのまま待つ。

呼び出しは control.py の窓口（point / selection）と、同じフォルダの fl_point.py から。
"""

import fnmatch

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

COLORS = {
    "pink": "#ff4f9a", "red": "#e5484d", "blue": "#2f7df6",
    "green": "#2fae5f", "orange": "#f08c1a", "purple": "#8e4ec6",
}
DEFAULT_COLOR = "pink"
DEFAULT_SEC = 30
OK_HOLD_SEC = 4      # 正解のあと、この秒数だけ「そうそれ～」を見せて消す
TICK_MS = 150        # 窓を動かしたりスクロールしたりしても追いかける間隔
PAD = 0              # 囲いと対象の隙間。行は詰まっているので、広げると隣と重なる
BUBBLE_MAX_W = 280

# 触ってはいけないものの名前（既定）。--danger で足せる。大文字小文字は区別しない。
DANGER_DEFAULT = ["*.key", "*.pem", "*.pfx", "*.p12", "id_rsa*", "id_ed25519*", "*秘密鍵*"]

VERDICTS = {   # 判定: (吹き出しの文, 色, 強調)
    "ok": ("そうそれ～", "green", False),
    "wrong": ("ちゃうで～", "orange", False),
    "danger": ("あかんあかんあかん", "red", True),
}


def _color(name):
    return QColor(COLORS.get(name, name) if name else COLORS[DEFAULT_COLOR])


class _Mark:
    def __init__(self, key, target, note, color, strong=False):
        self.key, self.target, self.note = key, target, note
        self.color, self.strong = _color(color), strong


class Overlay(QWidget):
    """窓いっぱいに重なる、透明でクリックを通す部品。"""

    def __init__(self, win):
        super().__init__(win)
        self._win = win
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._marks = []
        self._rects = {}
        self._targets = []      # 正解のファイル名（指した名前）
        self._danger = []       # 触ってはいけない名前のパターン
        self._verdict = None    # None / "ok" / "wrong" / "danger"
        self._sel_rects = []
        self._watching = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._expire = QTimer(self)
        self._expire.setSingleShot(True)
        self._expire.timeout.connect(self.clear)
        self.hide()

    # --- 操作 ---------------------------------------------------------------
    def set_marks(self, marks, add=False, sec=DEFAULT_SEC, targets=None, danger=None):
        keys = {m.key for m in marks}
        base = [m for m in self._marks if add and m.key not in keys]
        self._marks = base + marks
        if targets is not None:
            self._targets = (self._targets if add else []) + list(targets)
            self._danger = (self._danger if add else []) + list(danger or [])
            self._connect_selection()
        self._expire.stop()
        if sec and sec > 0:
            self._expire.start(int(sec * 1000))
        # 指した時点で選んでいるものは、判定しない（最初から 1 行目が選ばれていることが多い）。
        # 作業者が選び直したときから、判定を始める。
        self._verdict = None
        self._refresh()
        self._timer.start(TICK_MS)

    def remove(self, key):
        self._marks = [m for m in self._marks if m.key != key]
        self._refresh()

    def clear(self):
        self._marks = []
        self._rects = {}
        self._targets = []
        self._danger = []
        self._verdict = None
        self._sel_rects = []
        self._timer.stop()
        self._expire.stop()
        self.hide()

    # --- 選んだものを見て、判定する -------------------------------------------
    def _connect_selection(self):
        if self._watching:
            return
        self._win.list.selectionModel().selectionChanged.connect(self._on_selection)
        self._watching = True

    def _on_selection(self, *_):
        if not self._targets:
            return
        before = self._verdict
        self._evaluate()
        if self._verdict == "ok" and before != "ok":
            self._expire.start(OK_HOLD_SEC * 1000)   # 正解を見せたら、少しして消える
        self._refresh()

    def _evaluate(self):
        """選んでいるものを、正解・不正解・触ってはいけないものに分ける。"""
        if not self._targets:
            self._verdict = None
            return
        names = [e.name for _, e in selected(self._win)]
        if not names:
            self._verdict = None
            return
        patterns = DANGER_DEFAULT + self._danger
        if any(fnmatch.fnmatch(n.casefold(), pat.casefold()) for n in names for pat in patterns):
            self._verdict = "danger"
            return
        wanted = set()
        model = self._win.model
        for t in self._targets:
            row = _match_row(model, t)
            if row is not None:
                wanted.add(model.entry(row).name)
        chosen = set(names)
        if chosen == wanted:
            self._verdict = "ok"
        elif chosen < wanted:
            self._verdict = None    # 正解の一部だけ選んでいる最中。待つ
        else:
            self._verdict = "wrong"

    # --- 位置の追従 ----------------------------------------------------------
    def _refresh(self):
        if not self._marks:
            self.clear()
            return
        self.setGeometry(self._win.rect())
        rects = {}
        for m in self._marks:
            r = resolve(self._win, m.target)
            if r is not None:
                rects[m.key] = r
        sel_rects = _selected_rects(self._win) if self._verdict else []
        if rects != self._rects or sel_rects != self._sel_rects or not self.isVisible():
            self._rects, self._sel_rects = rects, sel_rects
            self.raise_()
            self.show()
            self.update()

    # --- 描画 ---------------------------------------------------------------
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        placed = []
        # 指した印。判定が出ているあいだは、吹き出しを引っ込めて、判定を目立たせる
        items = [(m, self._rects[m.key]) for m in self._marks if m.key in self._rects]
        for m, r in _merge(items):
            self._ring(p, m, r, placed, with_note=not self._verdict)
        # 判定：選んだファイルの上に出す
        if self._verdict and self._sel_rects:
            text, color, strong = VERDICTS[self._verdict]
            vm = _Mark("verdict", None, text, color, strong)
            for m, r in _merge([(vm, r) for r in self._sel_rects]):
                self._ring(p, m, r, placed, with_note=True)
        p.end()

    def _ring(self, p, m, r, placed, with_note):
        ring = QRectF(r.adjusted(-PAD, -PAD, PAD, PAD))
        fill = QColor(m.color)
        fill.setAlpha(70 if m.strong else 40)
        p.setBrush(fill)
        p.setPen(QPen(m.color, 4 if m.strong else 2))
        p.drawRoundedRect(ring, 5, 5)
        if with_note and m.note:
            self._bubble(p, ring, m, placed)

    def _bubble(self, p, ring, m, placed):
        font = QFont(self.font())
        font.setPointSizeF(max(9.0, font.pointSizeF()) + (3 if m.strong else 0))
        font.setBold(True)
        fm = QFontMetrics(font)
        flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft)
        text_rect = fm.boundingRect(QRect(0, 0, BUBBLE_MAX_W, 1000), flags, m.note)
        w, h = text_rect.width() + 20, text_rect.height() + 14
        bounds = self.rect().adjusted(4, 4, -4, -4)
        gap = 14
        # 右・下・左・上の順に、窓に収まって、ほかの吹き出しと重ならない場所を選ぶ
        cands = [
            QRect(int(ring.right()) + gap, int(ring.center().y() - h / 2), w, h),
            QRect(int(ring.center().x() - w / 2), int(ring.bottom()) + gap, w, h),
            QRect(int(ring.left()) - gap - w, int(ring.center().y() - h / 2), w, h),
            QRect(int(ring.center().x() - w / 2), int(ring.top()) - gap - h, w, h),
        ]
        box = None
        for c in cands:
            if bounds.contains(c) and not any(c.intersects(q) for q in placed):
                box = c
                break
        if box is None:   # どこにも収まらないときは、窓の中に押し込む
            c = cands[1]
            c.moveLeft(max(bounds.left(), min(c.left(), bounds.right() - w)))
            c.moveTop(max(bounds.top(), min(c.top(), bounds.bottom() - h)))
            box = c
        placed.append(box)
        width = 4 if m.strong else 2
        p.setPen(QPen(m.color, width))
        p.drawLine(_edge_point(ring, box), _edge_point_box(box, ring))
        p.setBrush(QColor("#fff0f0") if m.strong else QColor("#fffdf5"))
        p.setPen(QPen(m.color, width))
        p.drawRoundedRect(QRectF(box), 8, 8)
        p.setFont(font)
        p.setPen(QColor("#a01018") if m.strong else QColor("#222222"))
        p.drawText(box.adjusted(10, 7, -10, -7), flags, m.note)


def _merge(items):
    """隣り合う行で、色が同じ印は、ひとつの囲いにまとめる（囲いが重ならないように）。

    items: (印, 四角) の並び。返すのも (印, 四角) の並びで、印は、まとめた中で
    最初に吹き出しの文を持つもの。
    """
    items = sorted(items, key=lambda mr: (mr[1].top(), mr[1].left()))
    groups = []   # [印, 四角, 色]
    for m, r in items:
        g = groups[-1] if groups else None
        if (g is not None and g[2] == m.color.name()
                and r.top() <= g[1].bottom() + 2 and r.left() < g[1].right()
                and r.right() > g[1].left()):
            g[1] = g[1].united(r)
            if not g[0].note and m.note:
                g[0] = m
        else:
            groups.append([m, QRect(r), m.color.name()])
    return [(g[0], g[1]) for g in groups]


def _edge_point(ring, box):
    """囲いの縁のうち、吹き出しに近い点。"""
    c = box.center()
    x = min(max(c.x(), ring.left()), ring.right())
    y = min(max(c.y(), ring.top()), ring.bottom())
    return QPoint(int(x), int(y))


def _edge_point_box(box, ring):
    """吹き出しの縁のうち、囲いに近い点。"""
    c = ring.center()
    x = min(max(int(c.x()), box.left()), box.right())
    y = min(max(int(c.y()), box.top()), box.bottom())
    return QPoint(x, y)


# --- 対象を探す・選びを読む ------------------------------------------------------
def selected(win):
    """いま選んでいる行。(行番号, Entry) の並び（上から順）。"""
    rows = {i.row() for i in win._current_view().selectionModel().selectedIndexes()}
    out = []
    for r in sorted(rows):
        e = win.model.entry(r)
        if e is not None:
            out.append((r, e))
    return out


def _selected_rects(win):
    view = win._current_view()
    vp = view.viewport()
    rects = []
    for r, _ in selected(win):
        rect = view.visualRect(win.model.index(r, 0))
        if rect.isEmpty() or not vp.rect().intersects(rect):
            continue
        clipped = rect.intersected(vp.rect())
        rects.append(QRect(vp.mapTo(win, clipped.topLeft()), clipped.size()))
    return rects


def resolve(win, target):
    """窓の中での、対象の四角（窓の座標）。見えないときは None。

    target は、一覧のファイル名（完全一致を先に、なければ部分一致）か、
    サイドバーの項目の名前。一覧のほうを先に探す。
    """
    r = _find_in_list(win, target, scroll=False)
    if r is not None:
        return r
    return _find_in_sidebar(win, target)


def _match_row(model, target):
    t = target.casefold()
    partial = None
    for row in range(model.rowCount()):
        e = model.entry(row)
        if e is None:
            continue
        n = e.name.casefold()
        if n == t:
            return row
        if partial is None and t in n:
            partial = row
    return partial


def _find_in_list(win, target, scroll):
    view = win._current_view()
    model = win.model
    row = _match_row(model, target)
    if row is None:
        return None
    index = model.index(row, 0)
    if scroll:
        view.scrollTo(index)
    rect = view.visualRect(index)
    vp = view.viewport()
    if rect.isEmpty() or not vp.rect().intersects(rect):
        return None
    clipped = rect.intersected(vp.rect())
    return QRect(vp.mapTo(win, clipped.topLeft()), clipped.size())


def _find_in_sidebar(win, target):
    sb = win.sidebar
    t = target.casefold()
    for i in range(sb.count()):
        item = sb.item(i)
        if item.text().casefold() == t or t in item.text().casefold():
            rect = sb.visualItemRect(item)
            vp = sb.viewport()
            if rect.isEmpty() or not vp.rect().intersects(rect):
                continue
            clipped = rect.intersected(vp.rect())
            return QRect(vp.mapTo(win, clipped.topLeft()), clipped.size())
    return None


def find_exists(win, target):
    """見つかるか。一覧にあれば、見えるところまでスクロールしておく。"""
    if _find_in_list(win, target, scroll=True) is not None:
        return True
    return _find_in_sidebar(win, target) is not None


# --- 窓口 ---------------------------------------------------------------------
def _overlay_of(win):
    ov = getattr(win, "_kokoyade", None)
    if ov is None:
        ov = Overlay(win)
        win._kokoyade = ov
    return ov


def _front_window(windows):
    win = QApplication.activeWindow()
    if win in windows:
        return win
    return windows[-1] if windows else None


def selection(windows):
    """一番手前の窓で、いま選んでいるファイルのパスの一覧。"""
    win = _front_window(windows)
    if win is None:
        return []
    return [e.path for _, e in selected(win)]


def handle(req, windows):
    """control.py から呼ばれる。成功なら None、断るときは理由の文字列を返す。

    req: {"targets": [名前...], "note": str, "color": str, "key": str,
          "add": bool, "remove": str, "clear": bool, "sec": number,
          "danger": [名前のパターン...], "watch": bool}
    watch が真（既定）なら、指したあとの「選び」を見て、判定を出す。
    """
    win = _front_window(windows)
    if win is None:
        return "窓がありません"
    ov = _overlay_of(win)
    if req.get("clear"):
        for w in windows:
            ov_w = getattr(w, "_kokoyade", None)
            if ov_w is not None:
                ov_w.clear()
        return None
    if req.get("remove"):
        ov.remove(req["remove"])
        return None
    targets = [t for t in req.get("targets", []) if t]
    if not targets:
        return "指す名前がありません"
    missing = [t for t in targets if not find_exists(win, t)]
    if missing:
        return "見つかりません: " + ", ".join(missing)
    color = req.get("color") or DEFAULT_COLOR
    note = req.get("note") or ""
    marks = [
        _Mark(req.get("key") or t, t, note if i == 0 else "", color)
        for i, t in enumerate(targets)
    ]
    watch = req.get("watch", True)
    ov.set_marks(
        marks, add=bool(req.get("add")), sec=req.get("sec", DEFAULT_SEC),
        targets=targets if watch else None, danger=req.get("danger") or [],
    )
    return None
