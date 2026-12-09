"""イースターエッグ：下のバーの左端か右端を押し続けると、芦毛の猫が出てくる。

  - 耳がバーの縁から出て、ピクピク動く
  - 尻尾が出て、ファイルの表面をなでる
  - 前脚（あんよ）が出て、気に入らない名前のファイルに猫パンチをして、肉球の形の凹みを残す

凹みは、右クリックメニューの「猫の足跡を消す」を選ぶまで残る（%APPDATA%\\Filer\\pawprints.json）。
ファイルには何も書き込まない。表示だけ。

絵は、楕円の組み合わせではなく、輪郭の曲線（ベジェ）で描く。
Qt に依存する。何をどこに描くかの情報は、main.py が関数で渡す。
"""

import json
import math
import os
import random
import re

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QWidget

# --- 気に入らない名前（猫が選ぶ） ------------------------------------------------
# 名前の雑さを点にして、いちばん高いものを殴る。同点なら、長い名前。
_DISLIKE = [
    (r"新しいフォルダー|新規|無題|untitled|new folder", 5),
    (r"コピー|copy|\(\d+\)|（\d+）", 4),
    (r"最終|final|最新|決定版|_v\d+|v\d+$", 3),
    (r"~\$|\.tmp$|\.bak$|^tmp|^temp", 3),
    (r"[ 　]{2,}", 2),
    (r"[０-９Ａ-Ｚａ-ｚ]", 1),   # 全角の英数字
]


def dislike_score(name):
    low = name.lower()
    score = sum(w for pat, w in _DISLIKE if re.search(pat, low))
    return score * 1000 + len(name)


def pick_target(items, punched):
    """items: [{'path','name','rect'}]。まだ殴っていないものから、いちばん気に入らないものを選ぶ。"""
    cand = [it for it in items if it["path"] not in punched] or items
    return max(cand, key=lambda it: dislike_score(it["name"])) if cand else None


# --- 色 ----------------------------------------------------------------------
FUR = QColor("#A9A8A2")
FUR_DARK = QColor("#7C7B75")
FUR_LIGHT = QColor("#EDEBE4")
OUTLINE = QColor("#3A3936")
EAR_INNER = QColor("#D9A9B8")
PAD = QColor("#C9778F")


def assets_dir():
    """絵の差し込み先。EXE を作り直さなくても、ここへ置くだけで差し替わる。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Filer", "cat")


def load_assets():
    """差し込まれた絵（透過 PNG）を読む。無いものは None（内蔵の絵を使う）。

    ear.png   耳 1 つ。上向き。付け根が、画像の下の真ん中。右の耳は、左右反転して使う
    tail.png  尻尾。上向きにまっすぐ。付け根が、画像の下の真ん中
    paw.png   前脚。下向き。肩が、画像の上の真ん中で、足先が、下の真ん中
    """
    from PySide6.QtGui import QPixmap
    out = {}
    for key in ("ear", "tail", "paw"):
        pm = QPixmap(os.path.join(assets_dir(), key + ".png"))
        out[key] = None if pm.isNull() else pm
    return out


def prints_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Filer", "pawprints.json")


def _bean(cx, cy, w, h, angle=0.0):
    """肉球 1 つ。楕円ではなく、上が少し細い、ふっくらしたしずく形。"""
    p = QPainterPath()
    p.moveTo(0, -h / 2)
    p.cubicTo(w * 0.42, -h / 2, w / 2, -h * 0.12, w * 0.46, h * 0.16)
    p.cubicTo(w * 0.42, h * 0.46, w * 0.16, h / 2, 0, h / 2)
    p.cubicTo(-w * 0.16, h / 2, -w * 0.42, h * 0.46, -w * 0.46, h * 0.16)
    p.cubicTo(-w / 2, -h * 0.12, -w * 0.42, -h / 2, 0, -h / 2)
    t = QTransform().translate(cx, cy).rotate(angle)
    return t.map(p)


def paw_print_path(cx, cy, size, angle):
    """猫の足跡（凹み用）。大きな肉球 1 つ（3 つの丸みのある台形）と、指の肉球 4 つ。"""
    s = size
    p = QPainterPath()
    main = QPainterPath()
    main.moveTo(-0.34 * s, 0.30 * s)
    main.cubicTo(-0.40 * s, 0.08 * s, -0.22 * s, -0.12 * s, 0, -0.12 * s)
    main.cubicTo(0.22 * s, -0.12 * s, 0.40 * s, 0.08 * s, 0.34 * s, 0.30 * s)
    main.cubicTo(0.30 * s, 0.46 * s, 0.14 * s, 0.40 * s, 0, 0.46 * s)
    main.cubicTo(-0.14 * s, 0.40 * s, -0.30 * s, 0.46 * s, -0.34 * s, 0.30 * s)
    main.closeSubpath()
    p.addPath(main)
    for dx, dy, a in ((-0.46, -0.28, -28), (-0.17, -0.52, -8), (0.17, -0.52, 8), (0.46, -0.28, 28)):
        p.addPath(_bean(dx * s, dy * s, 0.26 * s, 0.34 * s, a))
    t = QTransform().translate(cx, cy).rotate(angle)
    return t.map(p)


class CatLayer(QWidget):
    """窓全体にかぶせる、透明でクリックが通り抜ける層。猫の部品と、足跡の凹みを描く。

    get_items()   画面に見えているファイルの [{'path','name','rect'(この層の座標)}] を返す
    get_bar()     下のバー（ステータス欄）の四角を、この層の座標で返す
    """

    FPS = 30

    def __init__(self, parent, get_items, get_bar):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._get_items = get_items
        self._get_bar = get_bar
        self._active = False
        self._mode = "ears"
        self._side = "R"
        self._t = 0.0          # 出てから（秒）
        self._out = 0.0        # 0 = 隠れている、1 = 全部出ている
        self._phase = None     # 脚の動き：{'target', 't0', 'stage'}
        self._rng = random.Random(7)
        self.prints = self._load()    # {path: [[fx, fy, angle], ...]}
        self.assets = load_assets()
        self._punched = set()
        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / self.FPS))
        self._timer.timeout.connect(self._tick)

    # --- 足跡 ---------------------------------------------------------------
    def has_prints(self):
        return any(self.prints.values())

    def clear_prints(self):
        self.prints = {}
        self._punched.clear()
        self._save()
        self.update()

    def has_prints_for(self, paths):
        return any(self.prints.get(p) for p in paths)

    def clear_prints_for(self, paths):
        """指定したファイルの足跡だけを消す。"""
        for p in paths:
            self.prints.pop(p, None)
            self._punched.discard(p)
        self._save()
        self.update()

    def prints_in(self, folder):
        """folder の直下で、足跡が付いているパス。"""
        folder = os.path.normcase(os.path.abspath(folder))
        return [p for p, v in self.prints.items()
                if v and os.path.normcase(os.path.dirname(os.path.abspath(p))) == folder]

    def _load(self):
        try:
            with open(prints_path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, list)} \
            if isinstance(data, dict) else {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(prints_path()), exist_ok=True)
            with open(prints_path(), "w", encoding="utf-8") as f:
                json.dump(self.prints, f, ensure_ascii=False)
        except OSError:
            pass

    def refresh(self):
        """表示が変わった（移動・スクロール）ので、足跡の位置を描き直す。"""
        if self.has_prints() or self._active:
            self.update()

    # --- 出入り -------------------------------------------------------------
    MODES = ("ears", "tail", "paw")

    def start(self, side, mode=None):
        """出るのは、耳か、尻尾か、猫パンチのどれか 1 つ。mode を省くと、ランダム。"""
        if self._active:
            return
        self._mode = mode if mode in self.MODES else random.choice(self.MODES)
        self.assets = load_assets()     # 置き換えた絵を、出すたびに読み直す
        self._active = True
        self._side = side
        self._t = 0.0
        self._phase = None
        self._punched = set()
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self._timer.start()

    def stop(self):
        self._active = False     # 引っ込む動きの間も、タイマーは回す

    def _tick(self):
        dt = 1.0 / self.FPS
        self._t += dt
        goal = 1.0 if self._active else 0.0
        self._out += max(-dt * 2.5, min(dt * 2.5, goal - self._out))
        if self._active and self._out > 0.95 and self._mode == "paw":
            self._step_paw()
        if not self._active and self._out <= 0.0:
            self._timer.stop()
            self._phase = None
            if not self.has_prints():
                self.hide()
        self.update()

    # 脚の動き：伸びる(0.55 秒)→ 構える(0.2)→ 殴る(0.1)→ 戻る(0.5)→ 休む(0.6)
    def _step_paw(self):
        ph = self._phase
        if ph is None:
            target = pick_target(self._get_items(), self._punched)
            if target is None:
                return
            self._phase = {"target": target, "t0": self._t, "stage": "reach", "hit": False}
            return
        el = self._t - ph["t0"]
        if el < 0.55:
            ph["stage"] = "reach"
        elif el < 0.75:
            ph["stage"] = "ready"
        elif el < 0.85:
            ph["stage"] = "punch"
            if not ph["hit"]:
                ph["hit"] = True
                self._add_print(ph["target"])
        elif el < 1.35:
            ph["stage"] = "back"
        elif el < 1.95:
            ph["stage"] = "rest"
        else:
            self._phase = None

    def _add_print(self, item):
        r = item["rect"]
        fx = 0.5 + (self._rng.random() - 0.5) * 0.3
        fy = 0.38 + (self._rng.random() - 0.5) * 0.2
        ang = (self._rng.random() - 0.5) * 50
        self.prints.setdefault(item["path"], []).append([round(fx, 3), round(fy, 3), round(ang, 1)])
        self._punched.add(item["path"])
        self._save()

    # --- 描画 ---------------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        items = self._get_items()
        self._paint_prints(p, items)
        if self._out > 0.0:
            bar = self._get_bar()
            if bar is not None:
                self._paint_cat(p, bar, items)
        p.end()

    def _paint_prints(self, p, items):
        for it in items:
            for fx, fy, ang in self.prints.get(it["path"], ()):
                r = it["rect"]
                size = max(16.0, min(r.width(), r.height()) * 0.34)
                c = QPointF(r.left() + r.width() * fx, r.top() + r.height() * fy)
                self._paint_dent(p, c, size, ang)

    @staticmethod
    def _paint_dent(p, c, size, ang):
        """凹み。下と右の縁が明るく、上と左の縁が暗い。くぼんで見える。"""
        shape = paw_print_path(c.x(), c.y(), size, ang)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 80))
        p.translate(1.4, 1.4)
        p.drawPath(shape)
        p.translate(-1.4, -1.4)
        p.setBrush(QColor(0, 0, 0, 105))
        p.drawPath(shape)
        p.setBrush(QColor(0, 0, 0, 55))
        p.translate(1.0, 1.0)
        p.setClipPath(shape)
        p.drawPath(shape.translated(-2.0, -2.0))
        p.restore()

    def _paint_cat(self, p, bar, items):
        side = 1 if self._side == "L" else -1
        ax = bar.left() + 56 if self._side == "L" else bar.right() - 56
        top = bar.top()
        e = _ease(self._out)
        # 猫は、バーの後ろにいる。バーの縁より上だけを描く
        p.save()
        p.setClipRect(QRectF(0, 0, self.width(), top))
        if self._mode == "tail":
            self._paint_tail(p, ax, top, side, e)
        elif self._mode == "ears":
            self._paint_ears(p, ax, top, e)
        else:
            self._paint_paw(p, ax, top, side, e)
        p.restore()

    # 耳：縁から出る。ときどきピクッとする
    @staticmethod
    def _draw_up(p, pm, height, base, rot, e, mirror=False):
        """上向きの絵を、付け根（下の真ん中）を base に置いて描く。e=0 で隠れ、1 で全部出る。"""
        w = pm.width() * height / pm.height()
        p.save()
        p.translate(base)
        p.rotate(rot)
        if mirror:
            p.scale(-1, 1)
        p.translate(0, (1 - e) * height)
        p.drawPixmap(QRectF(-w / 2, -height, w, height), pm, QRectF(pm.rect()))
        p.restore()

    def _paint_ears(self, p, ax, top, e):
        pm = self.assets.get("ear")
        if pm is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            for k, sgn in enumerate((-1, 1)):
                tw = 0.0
                phase = (self._t * (1.3 + 0.37 * k) + k * 1.7) % 2.6
                if phase < 0.18:
                    tw = math.sin(phase / 0.18 * math.pi) * 16 * (1 if k == 0 else -1)
                self._draw_up(p, pm, 46, QPointF(ax + sgn * 20, top + 4), tw + sgn * 10, e, mirror=(sgn > 0))
            return
        rise = 34.0 * e
        for k, sgn in enumerate((-1, 1)):
            tw = 0.0
            phase = (self._t * (1.3 + 0.37 * k) + k * 1.7) % 2.6
            if phase < 0.18:
                tw = math.sin(phase / 0.18 * math.pi) * 16 * (1 if k == 0 else -1)
            ex = ax + sgn * 20
            p.save()
            p.translate(ex, top + 2)
            p.rotate(tw + sgn * 10)
            p.setPen(QPen(OUTLINE, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(FUR)
            outer = QPainterPath()
            outer.moveTo(-15, 4)
            outer.cubicTo(-14, -rise * 0.45, -8, -rise * 0.85, 0, -rise)
            outer.cubicTo(8, -rise * 0.85, 13, -rise * 0.4, 15, 4)
            outer.closeSubpath()
            p.drawPath(outer)
            inner = QPainterPath()
            inner.moveTo(-8, 2)
            inner.cubicTo(-8, -rise * 0.35, -4, -rise * 0.62, 0, -rise * 0.74)
            inner.cubicTo(4, -rise * 0.6, 8, -rise * 0.32, 8, 2)
            inner.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(EAR_INNER)
            p.drawPath(inner)
            p.restore()

    # 尻尾：縁から立ち上がって、ファイルの表面をなでるように、左右に揺れる
    def _paint_tail(self, p, ax, top, side, e):
        base = QPointF(ax + side * 70, top + 2)
        pm = self.assets.get("tail")
        if pm is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            self._draw_up(p, pm, 150, base, side * 12 + math.sin(self._t * 2.1) * 14, e)
            return
        length = 150.0 * e
        sway = math.sin(self._t * 2.1) * 0.55
        pts = []
        n = 24
        for i in range(n + 1):
            u = i / n
            ang = -math.pi / 2 + side * (0.25 + sway * u) * 1.0 + side * 0.9 * u * u
            seg = length / n
            if i == 0:
                pts.append(QPointF(base))
            else:
                last = pts[-1]
                pts.append(QPointF(last.x() + math.cos(ang) * seg, last.y() + math.sin(ang) * seg))
        # 先に行くほど細く、先端は丸い
        left, right = [], []
        for i, pt in enumerate(pts):
            u = i / n
            w = 8.5 * (1 - u) + 4.0 * u
            if i < n:
                d = pts[i + 1] - pt
            else:
                d = pt - pts[i - 1]
            ln = math.hypot(d.x(), d.y()) or 1.0
            nx, ny = -d.y() / ln, d.x() / ln
            left.append(QPointF(pt.x() + nx * w, pt.y() + ny * w))
            right.append(QPointF(pt.x() - nx * w, pt.y() - ny * w))
        path = QPainterPath(left[0])
        for q in left[1:]:
            path.lineTo(q)
        tip = pts[-1]
        d = pts[-1] - pts[-2]
        ln = math.hypot(d.x(), d.y()) or 1.0
        path.quadTo(QPointF(tip.x() + d.x() / ln * 7, tip.y() + d.y() / ln * 7), right[-1])
        for q in reversed(right[:-1]):
            path.lineTo(q)
        path.closeSubpath()
        p.setPen(QPen(OUTLINE, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(FUR)
        p.drawPath(path)

    # 前脚：縁から伸びて、狙ったファイルを殴る
    def _paint_paw(self, p, ax, top, side, e):
        ph = self._phase
        base = QPointF(ax - side * 62, top + 8)
        if ph is None:
            return
        tgt = ph["target"]["rect"].center()
        tgt = QPointF(tgt.x(), ph["target"]["rect"].top() + ph["target"]["rect"].height() * 0.4)
        el = self._t - ph["t0"]
        stage = ph["stage"]
        if stage == "reach":
            k = _ease(min(el / 0.55, 1.0))
            pos = base + (tgt - base) * k
            lift = 0.0
        elif stage == "ready":
            pos = tgt + QPointF(0, -14 - 3 * math.sin((el - 0.55) * 30))
            lift = 1.0
        elif stage == "punch":
            k = (el - 0.75) / 0.1
            pos = tgt + QPointF(0, -14 * (1 - k))
            lift = 0.0
        elif stage == "back":
            k = _ease((el - 0.85) / 0.5)
            pos = tgt + (base - tgt) * k
            lift = 0.0
        else:
            return
        self._draw_arm_and_paw(p, base, pos, lift)

    def _draw_arm_and_paw(self, p, base, pos, lift):
        d = pos - base
        ln = math.hypot(d.x(), d.y())
        if ln < 6:
            return
        ang = math.degrees(math.atan2(d.y(), d.x())) - 90   # 局所の +y（腕の伸びる向き）を d に合わせる
        p.save()
        p.translate(base)
        p.rotate(ang)
        L = ln
        pm = self.assets.get("paw")
        if pm is not None:      # 肩を base に、足先を pos に合わせて、縦に引き伸ばす
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            w = min(pm.width() * 0.9, 44.0)
            p.drawPixmap(QRectF(-w / 2, 0, w, L + 6), pm, QRectF(pm.rect()))
            p.restore()
            return
        w0, w1 = 15.0, 11.0
        arm = QPainterPath()
        arm.moveTo(-w0, 0)
        arm.cubicTo(-w0 * 0.9, L * 0.35, -w1 * 1.2, L * 0.7, -w1, L - 10)
        arm.cubicTo(-w1 * 0.95, L - 2, -w1 * 0.5, L + 6, 0, L + 7)
        arm.cubicTo(w1 * 0.5, L + 6, w1 * 0.95, L - 2, w1, L - 10)
        arm.cubicTo(w1 * 1.2, L * 0.7, w0 * 0.9, L * 0.35, w0, 0)
        arm.closeSubpath()
        p.setPen(QPen(OUTLINE, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(FUR)
        p.drawPath(arm)
        # 白い足先（足袋）
        mitt = QPainterPath()
        mitt.moveTo(-w1 * 1.02, L - 16)
        mitt.cubicTo(-w1 * 1.1, L - 6, -w1 * 0.55, L + 6, 0, L + 7)
        mitt.cubicTo(w1 * 0.55, L + 6, w1 * 1.1, L - 6, w1 * 1.02, L - 16)
        mitt.cubicTo(w1 * 0.5, L - 20, -w1 * 0.5, L - 20, -w1 * 1.02, L - 16)
        p.setBrush(FUR_LIGHT)
        p.drawPath(mitt)
        if lift:    # 構えたとき、肉球が見える
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(PAD)
            p.drawPath(paw_print_path(0, L - 2, 11, 180))
        p.restore()


def _ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3
