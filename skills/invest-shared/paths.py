"""invest 域临时路径与外部工具定位（2026-09-02 定稿；2026-09-24 跨平台化；2026-12-05 去本机硬编码）。

**平台解析（三层）**：环境变量覆盖 > 平台探测 > platform.toml 内置中性默认值。
- 探测依据：环境含 WORKBUDDY_* 特征变量（如 WORKBUDDY_APP_NAME）→ workbuddy；否则 → hermes（默认）
- 配置真源：本目录 platform.toml [platform.<平台>] 段（相对路径自动挂在系统临时目录 tempfile.gettempdir() 下）
- 外部工具 / 材料路径（ACORN_BIN / IR_MATERIALS / FIN_DOWN_DIR）全部优先读环境变量，未设置时回落到
  中性默认值（PATH 查找或相对目录），不在代码里写死本机绝对路径或外部仓库名。

标准子目录布局（各平台一致，仅根不同）：
- scratch/            归档中转（report.md / entity_update.md）+ 临时脚本（xx.py / calc_*.py）
- 三件套_{公司}/      三件套工作目录（行情/年表/原文/报告/断点）
- 域根平铺            脚本自命名产物（us_financials_<TICKER>.json / us10k_<TICKER>/ 等）
"""
import os
import shutil
import tempfile
from pathlib import Path

_SHARED_DIR = Path(__file__).resolve().parent


def _parse_toml(text: str) -> dict:
    """纯 Python 3.10 标准库解析简单 TOML（支持 [section.sub]、key = "value" 与 # 注释）。"""
    cfg: dict = {}
    cur = cfg
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        header = line.split("#", 1)[0].strip()
        if header.startswith("[") and header.endswith("]"):
            cur = cfg
            for part in header[1:-1].strip().split("."):
                cur = cur.setdefault(part.strip(), {})
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if v.startswith(('"', "'")):
                q = v[0]
                chars = []
                escaped = False
                escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
                for ch in v[1:]:
                    if escaped:
                        chars.append(escapes.get(ch, ch))
                        escaped = False
                    elif ch == "\\" and q == '"':
                        escaped = True
                    elif ch == q:
                        break
                    else:
                        chars.append(ch)
                v = "".join(chars)
            else:
                v = v.split("#", 1)[0].strip()
            cur[k] = v
    return cfg


def env_platform() -> str:
    """平台探测：WORKBUDDY_* 特征变量 → workbuddy；否则 hermes（现状默认）。

    覆盖口：环境变量 WB_SKILL_PLATFORM / SKILL_PLATFORM 可强制指定（调试用）。
    """
    forced = os.environ.get("WB_SKILL_PLATFORM") or os.environ.get("SKILL_PLATFORM")
    if forced:
        return forced
    if any(k.startswith("WORKBUDDY_") for k in os.environ):
        return "workbuddy"
    return "hermes"


def _platform_config(platform: str) -> dict:
    text = (_SHARED_DIR / "platform.toml").read_text(encoding="utf-8")
    cfg = _parse_toml(text)
    return cfg.get("platform", {}).get(platform) or cfg["platform"]["hermes"]


def _resolve_tmp_root(raw: str) -> Path:
    """解析临时目录：绝对路径/含 ~ 走 expanduser；相对路径挂到系统临时目录 tempfile.gettempdir() 下。"""
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p
    return Path(tempfile.gettempdir()) / p


PLATFORM = env_platform()
_platform_cfg = _platform_config(PLATFORM)

# invest 域临时命名空间（环境变量 INVEST_TMP 优先，缺省取 platform.toml 并挂在系统临时目录下）
INVEST_TMP = _resolve_tmp_root(os.environ.get("INVEST_TMP") or _platform_cfg["invest_tmp"])

# 外部工具与材料目录（均优先读环境变量，缺省给中性相对默认值或 PATH 查找）
ACORN_BIN = os.environ.get("ACORN_BIN") or shutil.which("acorn") or ""
IR_MATERIALS = Path(os.environ.get("IR_MATERIALS") or "ir-materials").expanduser()
FIN_DOWN_DIR = Path(os.environ.get("FIN_DOWN_DIR") or "financial-downloader").expanduser()


def invest_tmp(*parts: str) -> Path:
    """返回 invest 命名空间下的路径（路径的父目录自动创建，末段若是目录请自行 mkdir）。"""
    p = INVEST_TMP.joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p
