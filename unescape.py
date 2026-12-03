"""アドレスバーに貼られたエスケープ表記を、読める文字に直す。

対応する形:
  %E6%97%A5%E6%9C%AC        URL エンコード（UTF-8）
  file:///C:/Users/%E6%97%A5  file URL（Windows のパスへ直す）
  \\u65e5\\u672c            Unicode エスケープ（\\uXXXX、サロゲートペア可）

C:\\users\\... のような普通のパスを壊さないよう、\\u は「後ろに 16 進が
ちょうど 4 桁続く」ときだけ変換する。
"""

import re
import urllib.parse

_PERCENT = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_UNICODE = re.compile(r"\\u([0-9A-Fa-f]{4})")


def _percent(text):
    # 連続する %XX だけをまとめて UTF-8 として復号する。復号できなければそのまま残す。
    def repl(m):
        try:
            return urllib.parse.unquote(m.group(0), errors="strict")
        except UnicodeDecodeError:
            return m.group(0)

    return _PERCENT.sub(repl, text)


def _unicode(text):
    # \uD83D\uDE00 のような上位・下位サロゲートの組は 1 文字にまとめる。
    def repl(m):
        code = int(m.group(1), 16)
        return chr(code) if not 0xD800 <= code <= 0xDFFF else m.group(0)

    text = re.sub(
        r"\\u([dD][89abAB][0-9A-Fa-f]{2})\\u([dD][c-fC-F][0-9A-Fa-f]{2})",
        lambda m: chr(
            0x10000 + ((int(m.group(1), 16) - 0xD800) << 10) + (int(m.group(2), 16) - 0xDC00)
        ),
        text,
    )

    return _UNICODE.sub(repl, text)


def _file_url(text):
    s = text.strip()
    if s.lower().startswith("file:///"):
        body = s[8:]
        if re.match(r"[A-Za-z]:", body):
            return body.replace("/", "\\")
        return "\\\\" + body.replace("/", "\\")
    if s.lower().startswith("file://"):
        # file://server/share/... は UNC
        return "\\\\" + s[7:].replace("/", "\\")
    return text


def decode(text):
    """変換できる表記があれば直した文字列を、なければ元の文字列をそのまま返す。"""
    if "%" not in text and "\\u" not in text and not text.lower().startswith("file:"):
        return text
    out = _file_url(text)
    out = _percent(out)
    out = _unicode(out)
    return out
