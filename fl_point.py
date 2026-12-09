"""ここやで～ for Filer：起動中の Filer に「これだよ」と指し示してもらう。

    python fl_point.py HOW_TO_INSTALL.pdf --note "これを NAS に入れてください"
    python fl_point.py a.pdf b.crt --color blue --sec 60
    python fl_point.py 配布用 --add --key dest --note "ここに置く"
    python fl_point.py HOW_TO_INSTALL.pdf --danger "*.bak"     # 触ってはいけないものを足す
    python fl_point.py --selection                             # いま選んでいるファイルを読む
    python fl_point.py --remove dest
    python fl_point.py --clear

名前は、いま開いている一覧のファイル・フォルダか、サイドバーの項目。
完全一致を先に探し、なければ部分一致。表示だけで、何も書き換えない。

指したあとで作業者がファイルを選ぶと、選んだものを見て表示が変わる（--no-watch で止める）。
  同じものを選んだ   → 緑で「そうそれ～」
  違うものを選んだ   → 橙で「ちゃうで～」
  触ってはいけないもの → 赤で「あかんあかんあかん」
                       （*.key、*.pem、*.pfx、*.p12、id_rsa*、名前に「秘密鍵」を含むもの。--danger で足せる）

Filer のコード（control.py の名前付きパイプ \\\\.\\pipe\\Filer-<PID>）に頼むので、
PySide6 は要らない。標準ライブラリだけで動く。

終了コード: 0 成功 / 1 頼みが断られた / 2 Filer が見つからない
"""

import argparse
import glob
import json
import sys
import time

PIPE_GLOB = r"\\.\pipe\Filer-*"


def find_pipes():
    # 作った順の新しいものを先に
    paths = glob.glob(PIPE_GLOB)
    return sorted(paths, key=lambda p: int(p.rsplit("-", 1)[-1]) if p.rsplit("-", 1)[-1].isdigit() else 0,
                  reverse=True)


def send(pipe, line, timeout=5.0):
    data = (line + "\n").encode("utf-8")
    deadline = time.time() + timeout
    while True:
        try:
            with open(pipe, "r+b", buffering=0) as f:
                f.write(data)
                return f.readline().decode("utf-8", errors="replace").strip()
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.1)


def ask(line):
    """起動中の Filer に頼む。返事（1 行）を返す。見つからなければ None。"""
    reply = None
    for pipe in find_pipes():   # 起動中の Filer が複数あっても、対応している 1 つに頼む
        try:
            reply = send(pipe, line)
        except OSError:
            continue
        if reply.startswith("busy 知らない頼み"):   # 古い Filer は飛ばす
            continue
        break
    return reply


def main(argv=None):
    ap = argparse.ArgumentParser(description="起動中の Filer に、画面の部品を指し示してもらう")
    ap.add_argument("targets", nargs="*", help="指すファイル・フォルダ・サイドバー項目の名前")
    ap.add_argument("--note", default="", help="最初の対象の横に出す吹き出しの文")
    ap.add_argument("--color", default="pink",
                    help="pink（既定）、red、blue、green、orange、purple、#rrggbb")
    ap.add_argument("--key", default="", help="この印の名前（--remove で消せる）")
    ap.add_argument("--add", action="store_true", help="ほかの印を残したまま足す")
    ap.add_argument("--remove", metavar="KEY", help="その名前の印だけを消す")
    ap.add_argument("--clear", action="store_true", help="全部の印を消す")
    ap.add_argument("--sec", type=float, default=30,
                    help="自動で消えるまでの秒数（既定 30、0 で消えない）")
    ap.add_argument("--danger", action="append", default=[], metavar="PATTERN",
                    help="触ってはいけない名前（*.bak のような書き方）。何回でも書ける")
    ap.add_argument("--no-watch", action="store_true", help="選びを見て反応するのをやめる")
    ap.add_argument("--selection", action="store_true",
                    help="いま選んでいるファイルのパスを 1 行ずつ出す")
    a = ap.parse_args(argv)

    if a.selection:
        reply = ask("selection")
        if reply is None:
            print("Filer が起動していません（または古い版です）", file=sys.stderr)
            return 2
        if not reply.startswith("ok "):
            print(reply, file=sys.stderr)
            return 1
        for path in json.loads(reply[3:]):
            print(path)
        return 0

    if not (a.targets or a.remove or a.clear):
        ap.error("指す名前、--remove、--clear、--selection のどれかが要ります")

    req = {"targets": a.targets, "note": a.note, "color": a.color, "key": a.key,
           "add": a.add, "remove": a.remove or "", "clear": a.clear, "sec": a.sec,
           "danger": a.danger, "watch": not a.no_watch}
    reply = ask("point " + json.dumps(req, ensure_ascii=False))
    if reply == "ok":
        return 0
    if reply is None:
        print("Filer が起動していません", file=sys.stderr)
        return 2
    print(reply or "返事がありません", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
