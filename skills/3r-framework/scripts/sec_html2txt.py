#!/usr/bin/env python3
"""SEC 20-F/10-K HTML → 带行号 TXT（供 filing_extract.py / filings_grep.py 消费）"""
import argparse, html.parser, re

_SKIP_TAGS = frozenset({
    "script", "style", "ix:header", "ix:hidden", "ix:resources", "ix:references",
})
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_HIDDEN_STYLE_RE = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)


class TextExtractor(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self._skip_stack = []

    def _is_hidden(self, tag, attrs):
        if tag in _SKIP_TAGS:
            return True
        for k, v in attrs:
            if (k or "").lower() == "style" and v and _HIDDEN_STYLE_RE.search(v):
                return True
        return False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if self._skip_stack:
            if t not in _VOID_TAGS:
                self._skip_stack.append(t)
            return
        if self._is_hidden(t, attrs):
            if t not in _VOID_TAGS:
                self._skip_stack.append(t)
            return
        if t in ("p", "div", "tr", "br", "table", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")
        elif t == "td":
            self.parts.append(" ")

    def handle_startendtag(self, tag, attrs):
        t = tag.lower()
        if self._skip_stack or self._is_hidden(t, attrs):
            return
        if t == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._skip_stack:
            if t == self._skip_stack[-1]:
                self._skip_stack.pop()
            elif t in self._skip_stack:
                while self._skip_stack and self._skip_stack[-1] != t:
                    self._skip_stack.pop()
                if self._skip_stack:
                    self._skip_stack.pop()
            return
        if t in ("p", "div", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip_stack:
            self.parts.append(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src", help="输入 SEC HTML 文件路径")
    ap.add_argument("dst", help="输出带行号 TXT 文件路径")
    args = ap.parse_args()
    p = TextExtractor()
    p.feed(open(args.src, encoding="utf-8", errors="ignore").read())
    text = "".join(p.parts)
    # 压缩空白但保留行结构
    lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln]
    with open(args.dst, "w") as f:
        for i, ln in enumerate(lines, 1):
            f.write(f"L{i} {ln}\n")
    print(f"{args.dst}: {len(lines)} lines")


if __name__ == "__main__":
    main()
