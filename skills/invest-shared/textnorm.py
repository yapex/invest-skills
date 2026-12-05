"""invest 域文本归一化唯一权威版（2026-09-09 SOLID S2 拆分）

两个消费者语义有差，本文件只收共同核心（繁→简 + NFKC），差异部分各自保留：
- quote_verify（引文校验）: NFKC + 标点统一 + 去空白 —— 语义=「排版无关的字面比对」
- verify_engine（数字校验）: 千分位去除 + 空白折叠 —— 语义=「数字存在性比对」

历史：两处各自定义 _norm 同名不同实（zhconv+NFKC vs zhconv+去千分位），
改名/调整必漂移——收拢后单点维护（DRY），语义差异显式化。
"""
import unicodedata


def to_simplified(s: str) -> str:
    """繁→简（zhconv）；ImportError 时原文返回（零依赖降级）"""
    try:
        from zhconv import convert
        return convert(s, "zh-cn")
    except ImportError:
        return s


def nfkc(s: str) -> str:
    """Unicode NFKC：全半角/兼容字符归一"""
    return unicodedata.normalize("NFKC", s)
