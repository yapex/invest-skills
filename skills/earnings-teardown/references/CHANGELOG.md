# earnings-teardown 更新日志

- **v2.0.2** (2026-12-10)：移除固定 Markdown→HTML 转换脚本 `tools/build_report_html.py` 绑定，更新 `references/local-orchestration.md` 与 `references/report-narrative.md`——Markdown 仍为分析、验收与归档真源，如需交付 HTML 由 Agent 根据自身审美自由生成。
- **v2.0.1** (2026-12-10)：**实质门反绕过加固与港股/美元/负符号口径完善**：
  ① **门禁反绕过（`scripts/report_assertions.py`）**：`Q2` 收紧行号正则至两位数及以上（`L10+`/`第[1-9]\d*行`），防止 `L0/L1/L1.5/L2/L3` 证据层级标签顶包原文行号；`Q1` 自动豁免半年报/中报（如港股 H1）单季门槛，并将正文单季认定收紧为 `±16` 字符窗口 + 最近尺度优先（拦「本季……全年营收」与表头冲突绕过）；`H7` 量化阈值剔除 `个/家/季/月` 且仅核查作废条件列（时点核查排除首列判断）；`H3` 剔除 `笔/家/个` 等非金融计数单位；`F3` local 模式改用 `.py` 文件名正则并拦截否定句式；`Q3` 过滤空表/全破折号占位行；`H1` 忽略围栏代码块内的 `##` 行；删除未用常量 `FALSIFY_FALLBACK_RE`。
  ② **计算与多市场口径（`scripts/calc_verify.py`）**：`calc_margin_bridge()` 改由 `market_specs.get_market_spec(market)["core_absent_keys"]` 驱动豁免，港股默认豁免税附及未单列研发（单列时照常计算并附 `exempt_reason` 说明），新增负成本/负费用异常检测输出 `warnings` 并在质量穿透段提示；资产端转固监测改用 `_money_suffix(bundle)` 输出币种后缀（如 `亿 USD`）；补齐顶部 docstring 新增纯函数列表。
  ③ **文档对齐**：修正 `references/local-orchestration.md`（与 `SKILL.md`）对 `lint_report.py` / `accept_report.py` 共用 H8 检查及 `tools/build_report_html.py` 执行目录的说明。
- **v2.0.0** (2026-12-10)：**v2.0 极简主干、计算加固、插件化与实质门重构（对标 3R v3.0）**：
  ① **计算底座加固**：`scripts/calc_verify.py` 新增 `calc_margin_bridge()`（毛利率→净利率七档比率桥）、`calc_attribution_check()`（归属切割及少数损益/权益占比 >10pct 背离预警）与 `calc_capex_asset_check()`（固定资产/在建工程近 3 期环比及疑似转固信号），并接出 `== 质量穿透（比率桥 / 归属 / 资产端） ==` 段落（保持 `raw_inputs` 与 `bundle` 双路逐字等价）。
  ② **文档主干瘦身与插件化**：原 5 份必读规则 + 2 份本机运维合并精简为 `references/rules-methodology.md`、`references/rules-numeric.md`、`references/report-narrative.md` 与 `references/local-orchestration.md`（去除与 `../invest-shared/analysis-principles/SKILL.md` 重复定义，剥离音视频抓流教程）；美股大科技、财务子公司滤镜、周期与白酒、双阶段交互深挖、增量核验、连锁零售与梯媒 6 类场景抽离至 `adapters/*.md`；历史判例 `cases-1031.md`/`cases-1126.md` 与 `profiles/` 7 家样本归档至 `references/archive/`。
  ③ **7 节精简骨架与实质门验收**：`templates/report-template.md` 从 14 节+4 块隐藏注释压缩为 7 节精简骨架（消除三处问题/跟踪重复填空）；`scripts/report_assertions.py` 废弃机械 `F1`（隐藏注释）、`H2`（6 行评分表）与过宽 `H6` 禁词误杀，`F2` 改为仅显式 `--charts` 缺失时阻断，新增 `Q1`（双尺度定量）、`Q2`（一手溯源）、`Q3`（沉默与未解闭环）及强化 `H3`/`H7` 量化实质门槛；`scripts/lint_report.py` 统一支持 `--mode cloud|local`。
- **v1.18.0** (2026-12-08)：重构前基线版本——三市场独立需求单（`markets/{cn,hk,us}/requirements.md` + `market_specs.py`）、`calc_verify.py` 五条会计恒等式硬闸、`raw_inputs.json` 第二入口、`report_assertions.py`（H1–H8 + F1–F3）与 `invest-shared` 共享基座解耦（250 tests passed；更早版本史见 git log）。
