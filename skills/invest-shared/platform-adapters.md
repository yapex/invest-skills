# invest 域跨环境兼容说明

> **极简留壳（零断链）**。跨环境路径与 `INVEST_TMP` 唯一代码真源在 `paths.py` + `platform.toml`；读写/搜索/命令/子代理工具名由当前运行时自动决定，不再维护平台对照表。

通用底线：Python 一律 `uv run python ...`（禁 `pip install`）；临时脚本统一落 `$INVEST_TMP/scratch/`（禁 `/tmp`）。
