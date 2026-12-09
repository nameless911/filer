"""サイドバーに足した場所（お気に入り）の保存と操作。Qt に依存しない。

何をどの順で見せるかは main.py が決める。ここは「グループと場所の並び」を持って、
壊れない書き方でファイルに置くだけ。窓の状態（session.json）とは別のファイルにする。
お気に入りは窓ごとではなく、アプリ全体で 1 組だから。

消すのは、サイドバーの項目だけ。フォルダそのものには触らない。
"""

import json
import os
import tempfile

VERSION = 1
DEFAULT_GROUP = "お気に入り"


def default_path():
    """いつもの保存先。%APPDATA%\\Filer\\favorites.json（無ければホーム直下）。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Filer", "favorites.json")


def _key(path):
    """同じ場所を同じものと見なすための比較用の形（大文字小文字と区切りの違いを吸収する）。"""
    return os.path.normcase(os.path.abspath(path))


def label_of(path):
    """サイドバーに出す名前。フォルダ名、ドライブのルートならそのまま。"""
    trimmed = path.rstrip("\\/")
    name = os.path.basename(trimmed)
    return name or path


class Favorites:
    """groups は [{"name": 名前, "items": [パスの文字列, ...]}, ...]。"""

    def __init__(self, path=None):
        self.path = path or default_path()
        self.groups = []
        self.load()

    # --- 読み書き -----------------------------------------------------------
    def load(self):
        self.groups = []
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return
        for g in data.get("groups", []):
            if not isinstance(g, dict) or not isinstance(g.get("name"), str):
                continue
            items = [p for p in g.get("items", []) if isinstance(p, str) and p]
            self.groups.append({"name": g["name"], "items": items})

    def save(self):
        """置き換えで一瞬に書く。途中で落ちても、前の中身か新しい中身のどちらかが残る。"""
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "groups": self.groups}, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    # --- 調べる -------------------------------------------------------------
    def group_names(self):
        return [g["name"] for g in self.groups]

    def find(self, path):
        """(グループの番号, 項目の番号)。無ければ None。"""
        k = _key(path)
        for gi, g in enumerate(self.groups):
            for ii, p in enumerate(g["items"]):
                if _key(p) == k:
                    return gi, ii
        return None

    def contains(self, path):
        return self.find(path) is not None

    def _group(self, name):
        for g in self.groups:
            if g["name"] == name:
                return g
        return None

    # --- 変える（変えたら True。何も起きなければ False） -------------------------
    def add(self, path, group=None):
        """場所を足す。もうあれば足さない。グループが無ければ「お気に入り」を作る。"""
        if not path or self.contains(path):
            return False
        g = self._group(group) if group else (self.groups[0] if self.groups else None)
        if g is None:
            if group:
                self.groups.append({"name": group, "items": []})
                g = self.groups[-1]
            else:
                self.groups.append({"name": DEFAULT_GROUP, "items": []})
                g = self.groups[-1]
        g["items"].append(os.path.abspath(path))
        return True

    def remove(self, path):
        pos = self.find(path)
        if pos is None:
            return False
        gi, ii = pos
        del self.groups[gi]["items"][ii]
        return True

    def move_to_group(self, path, group):
        """別のグループの末尾へ移す。グループが無ければ作る。"""
        pos = self.find(path)
        if pos is None:
            return False
        gi, ii = pos
        if self.groups[gi]["name"] == group:
            return False
        item = self.groups[gi]["items"].pop(ii)
        g = self._group(group)
        if g is None:
            self.groups.append({"name": group, "items": []})
            g = self.groups[-1]
        g["items"].append(item)
        return True

    def move_within(self, path, delta):
        """同じグループの中で、delta（-1 で上、1 で下）だけ動かす。端なら何もしない。"""
        pos = self.find(path)
        if pos is None:
            return False
        gi, ii = pos
        items = self.groups[gi]["items"]
        j = ii + delta
        if not 0 <= j < len(items):
            return False
        items[ii], items[j] = items[j], items[ii]
        return True

    def move_item(self, path, group, index):
        """場所を、group の index 番目へ移す（ドラッグ＆ドロップ用）。別のグループでもよい。"""
        pos = self.find(path)
        dest = self._group(group)
        if pos is None or dest is None:
            return False
        before = [list(g["items"]) for g in self.groups]
        gi, ii = pos
        item = self.groups[gi]["items"].pop(ii)
        if self.groups[gi] is dest and ii < index:
            index -= 1          # 自分が抜けた分だけ、位置がずれる
        index = max(0, min(index, len(dest["items"])))
        dest["items"].insert(index, item)
        return before != [list(g["items"]) for g in self.groups]

    def move_group(self, name, before_index):
        """グループを、いまの before_index 番目のグループの前へ移す（末尾なら len）。"""
        g = self._group(name)
        if g is None:
            return False
        cur = self.groups.index(g)
        order = [x["name"] for x in self.groups]
        self.groups.pop(cur)
        if cur < before_index:
            before_index -= 1
        before_index = max(0, min(before_index, len(self.groups)))
        self.groups.insert(before_index, g)
        return order != [x["name"] for x in self.groups]

    def add_group(self, name):
        name = (name or "").strip()
        if not name or self._group(name):
            return False
        self.groups.append({"name": name, "items": []})
        return True

    def rename_group(self, old, new):
        new = (new or "").strip()
        g = self._group(old)
        if g is None or not new or (new != old and self._group(new)):
            return False
        g["name"] = new
        return True

    def remove_group(self, name):
        """グループごと、サイドバーから外す。中の場所も外れる（フォルダは消えない）。"""
        g = self._group(name)
        if g is None:
            return False
        self.groups.remove(g)
        return True
