"""外から「状態を保存して終わって」と頼まれる窓口。

build.ps1 が、起動しっぱなしの exe を上書きする前に使う。強制終了ではなく、
こちらで状態を保存してから自分で終わるので、再起動後に同じ窓とタブが戻る。

名前付きパイプ \\\\.\\pipe\\Filer-<プロセスID> で待ち受ける。
プロセス ID を名前に含めるので、ソースから動かしている分と exe の分が混ざらない。

やり取りは UTF-8 の一行ずつ：
  → quit-for-restart <保存先のパス>
  ← ok                  保存した。これから終わる
  ← busy <理由>          今は終われない（ダイアログやメニューが開いている等）

もう一つ、画面の部品を指し示す頼みも受ける（kokoyade.py、呼び出しは fl_point.py）：
  → point <JSON 1 行>   {"targets": ["名前"], "note": "吹き出しの文", ...}
  ← ok                  指した（表示だけで、何も書き換えない）
  ← busy <理由>          指せない（見つからない等）

フォルダを開く頼みも受ける（MCP から使う）：
  → open <JSON 1 行>    {"path": "C:\\\\AI\\\\docs", "new_tab": true}
  ← ok                  開いた
  ← busy <理由>          開けない（フォルダではない、存在しない等）

いま選んでいるファイルを読む頼みも受ける：
  → selection
  ← ok <JSON>           選んでいるファイルのパスの配列（一番手前の窓）
"""

import json
import os

from PySide6.QtNetwork import QLocalServer

_SERVER = None


def server_name(pid=None):
    return f"Filer-{pid or os.getpid()}"


def start(on_quit_request, on_point=None, on_selection=None, on_open=None):
    """待ち受けを始める。on_quit_request(path) は None（受けた）か理由の文字列を返す。

    受けたときは on_quit_request の中で保存まで済ませ、終了は返答の後に行う。
    on_point(request の dict) は、指し示す頼み用。None（指した）か理由の文字列を返す。
    on_selection() は、いま選んでいるファイルのパスの一覧（list）を返す。
    on_open(request の dict) は、フォルダを開く頼み用。None（開いた）か理由の文字列を返す。
    """
    global _SERVER
    if _SERVER is not None:
        return
    server = QLocalServer()
    QLocalServer.removeServer(server_name())
    if not server.listen(server_name()):
        return   # 窓口が作れなくても本体は動かす。ビルド側は窓を閉じる方法に切り替える。

    def on_connection():
        sock = server.nextPendingConnection()
        if sock is None:
            return

        def on_ready():
            if not sock.canReadLine():
                return
            line = bytes(sock.readLine()).decode("utf-8", errors="replace").strip()
            cmd, _, arg = line.partition(" ")
            if cmd == "point" and on_point is not None:
                try:
                    reason = on_point(json.loads(arg))
                except Exception as exc:   # 指し示すだけの機能で、本体を落とさない
                    reason = f"指せませんでした: {exc}"
                reply, accepted = ("ok", False) if reason is None else (f"busy {reason}", False)
            elif cmd == "open" and on_open is not None:
                try:
                    reason = on_open(json.loads(arg))
                except Exception as exc:
                    reason = f"開けませんでした: {exc}"
                reply, accepted = ("ok", False) if reason is None else (f"busy {reason}", False)
            elif cmd == "selection" and on_selection is not None:
                try:
                    reply = "ok " + json.dumps(on_selection(), ensure_ascii=False)
                except Exception as exc:
                    reply = f"busy 選択を読めませんでした: {exc}"
                accepted = False
            elif cmd != "quit-for-restart":
                reply, accepted = f"busy 知らない頼みです: {cmd}", False
            else:
                reason = on_quit_request(arg.strip() or None)
                reply, accepted = ("ok", True) if reason is None else (f"busy {reason}", False)
            sock.write((reply + "\n").encode("utf-8"))
            sock.flush()
            sock.waitForBytesWritten(1000)
            sock.disconnectFromServer()
            if accepted:
                from PySide6.QtWidgets import QApplication
                QApplication.quit()

        sock.readyRead.connect(on_ready)
        sock.disconnected.connect(sock.deleteLater)

    server.newConnection.connect(on_connection)
    _SERVER = server
