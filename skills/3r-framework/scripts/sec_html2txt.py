#!/usr/bin/env python3
"""SEC 20-F/10-K HTML → 带行号 TXT（供 filing_extract.py / filings_grep.py 消费）"""
import argparse, html.parser, re

class TextExtractor(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in ("p", "div", "tr", "br", "table", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")
        elif tag == "td":
            self.parts.append(" ")
    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("p", "div", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")
    def handle_data(self, data):
        if not self.skip:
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
