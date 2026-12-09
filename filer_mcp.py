"""Filer を AI から操作する MCP サーバー（標準ライブラリだけで動く。pip は要らない）。

起動中の Filer に、control.py の名前付きパイプ経由で頼む。道具は 4 つ：
  filer_open_folder  フォルダを新しいタブ（または新しい窓、いまのタブ）で開く
  filer_point        ファイル・フォルダを「ここやで～」と指し示す（選びを見て、そうそれ～ / ちゃうで～ / あかんあかんあかん）
  filer_selection    いま選んでいるファイルのパスを読む
  filer_clear        指し示した印を全部消す

つなぎ方（Claude Code）：
  claude mcp add filer -- py -3.12 C:\\Users\\shinoda.atsushi\\filer\\filer_mcp.py

通信は、改行区切りの JSON-RPC（MCP の stdio）。Filer に書き込むのは「開く」だけで、
ファイルの実行・削除・移動はできない（そもそも窓口に無い）。
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fl_point  # noqa: E402  Filer への頼み方（名前付きパイプ）を使い回す

SERVER_INFO = {"name": "filer", "version": "0.1.0"}
FALLBACK_PROTOCOL = "2025-06-18"

TOOLS = [
    {
        "name": "filer_open_folder",
        "description": "起動中の Filer でフォルダを開く。既定は新しいタブ。フォルダ以外（ファイル）は開かない。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "開くフォルダの絶対パス"},
                "new_tab": {"type": "boolean", "description": "新しいタブで開く（既定 true）。false ならいまのタブで移動する"},
                "new_window": {"type": "boolean", "description": "新しい窓で開く（既定 false）"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "filer_point",
        "description": (
            "Filer の画面で、いま開いているフォルダのファイル・フォルダ、またはサイドバーの項目を、"
            "囲いと吹き出しで指し示す（表示だけで、何も書き換えない）。"
            "指したあとに作業者が選ぶと、同じなら緑で「そうそれ～」、違えば橙で「ちゃうで～」、"
            "触ってはいけないもの（*.key、*.pem、*.pfx、*.p12、id_rsa*、名前に「秘密鍵」）なら赤で「あかんあかんあかん」と出る。"
            "先に filer_open_folder で目的のフォルダを開いておくこと。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {"type": "array", "items": {"type": "string"},
                            "description": "指す名前（完全一致を先に、なければ部分一致）"},
                "note": {"type": "string", "description": "最初の対象の横に出す吹き出しの文（短く、やわらかく）"},
                "color": {"type": "string", "description": "pink（既定）、red、blue、green、orange、purple、#rrggbb"},
                "sec": {"type": "number", "description": "自動で消えるまでの秒数（既定 30、0 で消えない）"},
                "danger": {"type": "array", "items": {"type": "string"},
                           "description": "触ってはいけない名前を足す（*.bak のような書き方）"},
                "watch": {"type": "boolean", "description": "選びを見て反応する（既定 true）"},
                "add": {"type": "boolean", "description": "ほかの印を残したまま足す"},
            },
            "required": ["targets"],
        },
    },
    {
        "name": "filer_selection",
        "description": "Filer で、いま作業者が選んでいるファイルのパスを読む（一番手前の窓）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "filer_clear",
        "description": "Filer に出している「ここやで～」の印を、全部消す。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _ask(line):
    reply = fl_point.ask(line)
    if reply is None:
        raise RuntimeError("Filer が起動していません（または、この機能に対応していない古い版です。再起動してください）")
    return reply


def _expect_ok(reply):
    if reply != "ok":
        raise RuntimeError(reply[5:] if reply.startswith("busy ") else (reply or "返事がありません"))


def call_tool(name, args):
    if name == "filer_open_folder":
        req = {"path": args["path"], "new_tab": args.get("new_tab", True),
               "new_window": args.get("new_window", False)}
        _expect_ok(_ask("open " + json.dumps(req, ensure_ascii=False)))
        where = "新しい窓" if req["new_window"] else ("新しいタブ" if req["new_tab"] else "いまのタブ")
        return f"{where}で開きました: {args['path']}"
    if name == "filer_point":
        req = {"targets": args["targets"], "note": args.get("note", ""), "color": args.get("color", "pink"),
               "key": "", "add": args.get("add", False), "remove": "", "clear": False,
               "sec": args.get("sec", 30), "danger": args.get("danger", []),
               "watch": args.get("watch", True)}
        _expect_ok(_ask("point " + json.dumps(req, ensure_ascii=False)))
        return "指しました: " + ", ".join(args["targets"])
    if name == "filer_selection":
        reply = _ask("selection")
        if not reply.startswith("ok "):
            raise RuntimeError(reply)
        paths = json.loads(reply[3:])
        return json.dumps(paths, ensure_ascii=False) if paths else "選んでいるファイルはありません"
    if name == "filer_clear":
        req = {"targets": [], "note": "", "color": "pink", "key": "", "add": False,
               "remove": "", "clear": True, "sec": 0, "danger": [], "watch": False}
        _expect_ok(_ask("point " + json.dumps(req, ensure_ascii=False)))
        return "印を消しました"
    raise KeyError(name)


def handle(msg):
    """1 件の JSON-RPC を処理して、返事（dict）か None（返事なし）を返す。"""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:   # 通知には返事をしない（notifications/initialized など）
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        proto = (msg.get("params") or {}).get("protocolVersion") or FALLBACK_PROTOCOL
        return ok({"protocolVersion": proto, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            text = call_tool(params.get("name"), params.get("arguments") or {})
            return ok({"content": [{"type": "text", "text": text}]})
        except KeyError:
            return err(-32602, f"知らない道具です: {params.get('name')}")
        except Exception as exc:   # 道具の失敗は、AI に読める形で返す（サーバーは落とさない）
            return ok({"content": [{"type": "text", "text": f"失敗しました: {exc}"}], "isError": True})
    return err(-32601, f"知らない呼び出しです: {method}")


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            reply = handle(json.loads(line))
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON を読めません"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
