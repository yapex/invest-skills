# `invest-skills` 编译—研判—水合（Compile–Judge–Hydrate）10× 预编译快路径对接指南

> **交付对象**：`gemini-dock` 编排器团队  
> **交付日期**：2026-12-16  
> **对应技能版本**：`data-pipeline v0.3.2` · `invest-shared v1.4.4` · `3r-framework v3.1.3` · `risk-scan v2.1.2` · `earnings-teardown v4.1.2`  
> **基线范围**：围绕 `RFC-invest-skills-zero-loop-10x.md` 落地 `A2-Safe` 架构（Wave 1 `[3r // risk-scan]` → Wave 2 `teardown`），**全部原有门禁断言（含 `lint_report.py --mode local`、`Q1–Q3`、`W1`/`W2` 中文 STE 100% 扫描）零放宽且持续加固（`3R Q2` 增防单季退化硬闸）**。

---

## 一、核心架构与五大工程护栏（相对原 RFC 的关键演进）

原 RFC 提出的「纯 0 轮单次成文 + 全量静态摘录」在实操中存在五类隐患：长附注漏抽被迫猜数、LLM 口算或幻觉编造 DCF 估值、`W2` 中文 STE 100% 与数值溯源门禁被绕过、`invest-shared` 反向耦合业务逻辑、以及单块大 JSON 脆弱解析。本次落地按以下五大护栏重塑：

| 护栏 | 设计决策 | 工程实现定位 |
|---|---|---|
| **1. 0–1 轮有界补证（Bounded Escalation）** | 默认 0 轮直出判断；`dossier_core.py` 按完整日期与期次降序定位**最新 1 份季报**（设 45% 预算上限防 10-Q 饿死年报）+ 至多 4 份历史年报（10-K/20-F/年报）分桶防挤出，同时提取并购剥离（`ma_divestiture`）、资本配置（`capital_allocation`）与战略承诺/坦诚认错（`strategy_candor`）跨年定性原文、附注地图 `note_index` 及报告期全量公告。若遇预摘录未覆盖的意外异动，模型可先输出 `need_evidence` JSON 触发主机 **1 次毫秒级批量切片** 后续写，绝不盲猜 | `skills/invest-shared/scripts/dossier_core.py`（`build_note_index` / `extract_evidence_windows` / `resolve_evidence_requests`）、`compile_dossier.py --resolve-evidence` |
| **2. 声明式 DCF / Reverse DCF 水合** | `3r` 模型不再手算估值或自行编写 DCF 公式，仅在 `valuation_params` JSON 填入正常化股东盈余基数、`g1`/`g2`、`risk_tier`/`certainty`/`payout`（**港股/跨币种必传 `fx`**）；水合器进程内实跑 `dcf_scenario.analyze(...)` 与 `implied_growth_revalue.g_two_stage(...)`，精确回填 `{{dcf.*}}` 占位符 | `skills/3r-framework/scripts/hydrate_ring.py`（`_run_declarative_valuation`，数值精度与缺 `fx` 快失败逻辑对齐 `dcf_scenario.py`） |
| **3. 全门禁 100% 等价 + 防篡改硬闸** | 不改动任何原有 `report_assertions.py` / `lint_report.py` / `report_lint.py` 规则。`brief_teardown.md` 内置中文 STE 100% 红线；`hydrate_core.py` 提供 `parse_judgment` 末行 `DONE` 剥离、`W1` 首现中文释义自动兜底、`audit_numeric_grounding` 多口径（FY/YTD/SQ/TTM/财司还原 `ground_truth_pool`）对照硬校验（失配写 `NUMERIC_GROUNDING_MISMATCH` 且返回非 0 退出码）、`3r` 未解析占位符报 `UNRESOLVED_PLACEHOLDER`、并移除 `teardown` 静默 `--skip-h8` 旁路 | `skills/invest-shared/scripts/hydrate_core.py`；三环 `scripts/hydrate_ring.py` |
| **4. 单向极薄解耦** | `invest-shared`（`dossier_core.py` / `hydrate_core.py` / `compile_dossier.py` / `hydrate_report.py`）**零业务规则硬编码、零业务 import**，仅作公共索引/缓存/块解析/W1/防篡改内核并通过子进程调度 `<skill>/scripts/compile_ring.py` 与 `hydrate_ring.py` | `skills/invest-shared/SKILL.md`（与具体生产者与业务规则单向隔离） |
| **5. 混合协议 + 跨环防矛盾 + 三市场实测** | 长分析文本全部用 Markdown 分块锚点 `<!-- BLOCK: name -->`，仅短配置/参数使用微型 JSON；新增确定性跨环冲突校验 `--check-cross-ring` 拦截 Wave 1 `[3r // risk-scan]` 逻辑撞车；通过 A 股 / 港股 / 美股三市场 E2E 回归 | `hydrate_core.py`（`parse_judgment` / `check_cross_ring_conflicts`）、`test_fastpath_e2e_three_markets.py` |

> **依赖约束不变**：`invest-shared` 与三业务 skill 全部预编译/水合脚本均为**纯 Python 3.10+ 标准库**（允许 `python3 -I -B <script> --help` 独立运行），无第三方依赖新增。

---

## 二、上游 `data-pipeline v0.3.2` 配套修复摘要

| 领域 | 修复内容 | 涉及模块 |
|---|---|---|
| **美股 SEC XBRL 补缺** | 新增 `SellExpense` + `AdminExpense` → 派生 `SGA` 映射（保留不重拆 `sell_expense`/`admin_expense` 铁律并记录来源说明）、扩充 `InterestExpense` 标签、`PPE_Gross − PPE_AccumDep` → 派生 `TotalFixedAsset`、`ShareBasedCompensation`/`AcquisitionsPaid`/`DebtIssued`/`DebtRepaid`（`CASHFLOW_SPECS`），并在 `manifest["xbrl_supplemental"]` 透出 `sell_and_marketing`、`general_and_admin`、`sbc_expense`、`buyback_paid`、`acquisitions_paid`、`debt_issued`、`debt_repaid`、`net_debt_issued` | `sec_xbrl.py` · `field_mapper.py` · `companion.py` · `bundle_builder.py` |
| **XBRL HTML/TXT 原件卫生** | 升级为 `HTMLParser` 状态栈深度剥离 `<ix:header>` / `<ix:hidden>` / `<ix:resources>` / `<ix:references>` / `<script>` / `<style>` 及 `display:none` / `visibility:hidden` 隐藏块；自动检测并重构超长单行脏缓存（`len(line1) >= 5000`）；对同报告期原件路径自动去重（`deduplicate_filing_paths`） | `data-pipeline` (`ir_materials.py`, `sec_edgar.py`) · `3r-framework` (`sec_html2txt.py`) |
| **电话会网页清洗与期次校核** | `clean_web_transcript` 剥离 Yahoo Finance 等网页导航与页脚噪点（水合保留原 1-based 行号映射）；`_extract_period` 改为标题优先并增设 `body_period`、`period_mismatch`、`nav_noise_lines` 质检字段 | `data-pipeline` (`transcript.py`) · `earnings-teardown` (`check_transcripts.py`) |

---

## 三、统一 CLI 契约与 JSON Schema

> **入口位置**（相对 `invest-skills` 仓库 `skills/` 根）：  
> - 编译：`skills/invest-shared/scripts/compile_dossier.py`  
> - 水合与跨环验收：`skills/invest-shared/scripts/hydrate_report.py`

### 3.1 预编译阶段：`compile_dossier.py`

```bash
python3 skills/invest-shared/scripts/compile_dossier.py \
  --bundle <work>/bundle.json \
  --manifest <work>/manifest.json \
  --materials-dir <ir_materials/company_dir> \
  --period FY2026Q3 \
  --out-dir <work>/compiled \
  --rings 3r,risk-scan,teardown \
  [--peers peer1_bundle.json,peer2_bundle.json] \
  [--focus "本期聚焦点"] \
  [--wave1-inputs 3r_report.md,risk_report.md] \
  [--skills-root <path/to/skills>] \
  [--no-cache] \
  --json
```

- **主要输出文件**（写入 `--out-dir`）：
  - `dossier.json` / `dossier.md`（按 **UTF-8 字节严格封顶 `≤ 24,576 B`** 并优先保留 `[L0风险]` 公告：含 `note_index` 附注地图、全量公告扫描 `announcements`、异常触发器 `anomaly_triggers`、离线同业对比 `peer_summaries`、L1/L1.5 带行号摘要 `evidence_registry`、多期全口径校对池 `ground_truth_pool`；Wave 2 复用同一 `--out-dir` 重编时自动合并保留 Wave 1 通过 `--resolve-evidence` 追加的 `escalated` 附注条目）
  - `brief_3r.md`、`brief_risk-scan.md`、`brief_teardown.md`（分环预编译任务书）
  - `precalc/`：`validate_all.json`、`risk_bundle.json`/`risk_bundle.txt`、`risk_summary_for_3r.json`、`3r_check.txt`、`3r_summary.json`、`teardown_verify.json`/`teardown_verify.txt`、`teardown_summary.json`
  - `.compile_cache.json`（仅当 `ok == true` 时写入，失败编译不缓存；缓存键融合 `bundle`、`materials_dir` mtime、`period`、`rings`、`peers`、`focus` 与 `wave1_inputs`；全链路拉起子脚本一律透传 `-B` + `PYTHONDONTWRITEBYTECODE=1` 兼容只读目录）

- **标准 JSON 返回**：
```json
{
  "ok": true,
  "cache_hit": false,
  "cache_key": "sha256_hex",
  "period": "FY2026Q3",
  "dossier_json": ".../dossier.json",
  "dossier_md": ".../dossier.md",
  "validation": { "passed": true, "rings": { "3r": {"ok": true}, "risk-scan": {"ok": true}, "teardown": {"ok": true} } },
  "rings": {
    "risk-scan": { "ok": true, "ring": "risk-scan", "brief_path": ".../brief_risk-scan.md", "risk_bundle_json": "...", "risk_summary_for_3r": "..." },
    "3r": { "ok": true, "ring": "3r", "brief_path": ".../brief_3r.md", "summary_path": ".../3r_summary.json", "check_txt_path": "..." },
    "teardown": { "ok": true, "ring": "teardown", "brief_path": ".../brief_teardown.md", "summary_path": ".../teardown_summary.json", "verify_json_path": "..." }
  },
  "elapsed_sec": 0.57
}
```

### 3.2 有界 1 轮补证：`compile_dossier.py --resolve-evidence`

当某环 LLM 输出含 `<!-- BLOCK: need_evidence -->`（或水合返回 `"status": "need_evidence"`）时，编排器将请求数组落盘为 JSON（最多 8 条 / 单条 35 行窗）并执行：

```bash
python3 skills/invest-shared/scripts/compile_dossier.py \
  --out-dir <work>/compiled \
  --resolve-evidence <work>/need_evidence.json \
  [--materials-dir <ir_materials/company_dir>] \
  --json
```

- 请求项字段：`{"file": "可选文件名或模糊片段", "query_or_section": "关键词或正则", "reason": "补抽目的", "line_start": 可选起始行, "line_end": 可选结束行}`
- 返回：`{"ok": true, "added_count": 1, "added": [...], "supplement_md": ".../evidence_supplement.md"}`；同时自动追加新 `[ref_num]` 进 `dossier.json` 并刷新 `dossier.md`，供该环 LLM 携带 `evidence_supplement.md` 作第 1 轮（也是唯一一轮）续判。

### 3.3 水合与原门禁验收：`hydrate_report.py`

```bash
python3 skills/invest-shared/scripts/hydrate_report.py \
  --ring {3r|risk-scan|teardown} \
  --dossier <work>/compiled/dossier.json \
  --judgment <work>/judgment_<ring>.md \
  --out <work>/report_<ring>.md \
  --mode local \
  --run-lint \
  [--append-done] \
  --json
```

- **水合行为**：
  1. 预处理并剥离文末独立 `DONE` 行后解析 `<!-- BLOCK: ... -->`（若存在非空 `need_evidence` 数组，立即返回 `{"ok": true, "status": "need_evidence", "ring": "...", "need_evidence": [...]}`，`exit 0`）；
  2. 执行环专属结构装配与衍生计算（`3r` 进程内运行 DCF/Reverse DCF 并在缺双币种 `fx` 或无效基数时返回 `status: "error"`, `failed_codes: ["VALUATION_PARAM_ERROR"]`, `exit 1`；若残留未解析 `{{dcf.*}}` 占位符则追加 `"UNRESOLVED_PLACEHOLDER"` 至 `failed_codes`）；
  3. 正文引文编排与净化（`[E1]` → `[1]`，自动剥离正文裸文件名/`L行号`/`[call ...]` 并汇总至文末索引表）；
  4. `auto_annotate_w1` 首现中文释义自动兜底（跳过 URL/链接目标/行内代码）；
  5. `normalize_currency_and_format` 清除裸 `¥` 符号并标准化 `DONE` 结尾；
  6. `audit_numeric_grounding` 对照 `dossier.ground_truth_pool` 与各环全量衍生期次（含 FY / YTD / SQ / TTM / 财司还原后 OCF，并将真实 `operating_margin` 与 `core_margin` 严格分栏）核验正文显式提及的核心金额与利润率数值（金额容差 `3%`、百分比容差 `0.8pp`，收紧正则防跨词错抓并排除分部/产物线/阈值/指引/调整后子句）；失配时追加 `NUMERIC_GROUNDING_MISMATCH` 至 `failed_codes` 并 `exit 1`；
  7. 启用 `--run-lint` 时以 `-B` + `PYTHONDONTWRITEBYTECODE=1` 子进程执行原 skill `lint_report.py --mode <mode> --json`（`risk-scan` 额外加跑 `check_report.py`）；`teardown` 会传入真实 `transcripts` 目录以执行完整 `H8` 校验（无静默 `--skip-h8` 旁路）。
- **关键返回字段**：
  - 通用：`ok`、`status` (`hydrated`|`need_evidence`|`error`)、`ring`、`report_path`、`w1_auto_annotated`、`purification_notes`、`currency_warnings`、`grounding` (`{checked, mismatches, ok}`)、`lint`、`failed_codes`、`warn_codes`
  - `3r` 专有：`dcf` (`{buy_zone, pess_ps, neutral_ps, opt_ps, implied_g_10y}`)、`unresolved_placeholders`
  - `risk-scan` 专有：`check_report_ok`、`check_report_output`
  - `teardown` 专有：`ste_diagnostics` (`{total_sents, long_sents_count, has_violations}`)

### 3.4 跨环冲突校验：`hydrate_report.py --check-cross-ring`

```bash
python3 skills/invest-shared/scripts/hydrate_report.py \
  --check-cross-ring \
  --3r-report <work>/report_3r.md \
  --risk-report <work>/report_risk-scan.md \
  [--teardown-report <work>/report_teardown.md] \
  --json
```

- 确定性检测规则：
  - `CROSS_RISK_EXCLUDE_VS_3R_PASS`（`severity: error`，阻断返回 `exit 1`）：`risk-scan` 判「⛔ 直接排除」而 `3r` 给「优秀/合格」定级；
  - `CROSS_RISK_HIGH_VS_3R_EXCELLENT`（`severity: warning`）：`risk-scan` 判「🔴 高风险」而 `3r` 给「优秀」定级；
  - `CROSS_FCF_NEG_NOTE`（`severity: info`）：`teardown` 提示当期 FCF 为负而 `3r` B4 标绿。

---

## 四、三环大模型增量输出协议（`<!-- BLOCK: name -->`）

LLM 只需基于各 `brief_<ring>.md` 按锚点输出增量研判（若需补抽原件，仅输出 `need_evidence` 块即可，水合器会自动识别分支）：

| 环别 | 必需 / 可选 `<!-- BLOCK: ... -->` 名称与格式 | 关键约定与占位符 |
|---|---|---|
| **通用补证** | `need_evidence`（JSON 数组，可选） | `[{"file": "...", "query_or_section": "...", "reason": "..."}]`；存在且非空时水合器直接返回 `need_evidence` |
| **3R (`3r`)** | `meta` (JSON) · `valuation_params` (JSON) · `summary_table_rows` · `business` · `pricing_power` · `moat_and_roic` · `people` · `price_narrative` · `falsify_rows` | ① `meta`: `tier_label`, `headline`, `pricing_grade`<br>② `valuation_params`: `owner_earnings_base` (>0 必传或由净利回落), `g1` (3 档小数列表), `g2`, `risk_tier` (`utility`/`core`/`volatile`), `rf`, `certainty` (`high`/`normal`), `payout`, 可选 `g3`/`g3_blindspot`/`base_reason`, **港股等跨币种必传 `fx`** (`1 quote_ccy = fx * report_ccy`)<br>③ `brief_3r.md` 经 `capital_allocation.py` 完整预编译 1–6 大计算器结论、**《商界局外人》十年资本配置五方向总账**（含资金来源判定、`shares_span`+加权股本交叉核验、SBC 占 OCF/回购比与「`NOPAT ÷ 期末投入资本（含商誉）`」重大并购前后 ROIC 追踪）及跨年定性原文；`people` **严禁以单季切片替代十年总账**（`Q2` 门禁强制拦截），须覆全五方向评价 + 3–5 年战略漂移五问核销（🟢/🟡/🔴）+ 坦诚认错核查（缺更早股东信/DEF 14A 时显式声明本地窗口边界）<br>④ `price_narrative` 支持占位符：`{{dcf.buy_zone}}`, `{{dcf.pess_ps}}`, `{{dcf.neutral_ps}}`, `{{dcf.opt_ps}}`, `{{dcf.implied_g_10y}}`, `{{dcf.sell_extreme}}`, `{{dcf.irr_3y}}`, `{{dcf.buy_zone_quote}}` |
| **排雷 (`risk-scan`)** | `meta` (JSON) · `conclusion_bullets` · `unexcluded_doubt` · `l0_section` · `signals_lead` · `signals_bullets` · `signals_tail` · `penetration_lead` · `penetration_bullets` · `penetration_tail` · `premises_lead` · `premises_bullets` · `falsify_rows` · `evidence_rows` | `meta`: `risk_tier` (`🟢 低风险`/`🟡 中风险`/`🟠 中高风险`/`🔴 高风险`/`⛔ 直接排除`), `headline`, `enterprise_type`；`brief_risk-scan.md` 完整保留 `[1/8]`–`[8/8]` 摘要、公告统计/L0 风险项、审计承诺原文与附注地图，正文引文仅用 `[1]`/`[2]`，详细出处集中 `evidence_rows`；水合后 `## 数据口径` 自动回填计算器 `gaps`/`zero_defaults`/`warnings` |
| **拆解 (`teardown`)** | `meta` (JSON) · `core_overview` · `issues_list` · `open_question` · `issues_detail` · `baseline_and_valuation` · `falsify_rows` · `silence_rows` · `prior_tracking` | ① `meta`: `accounting_standard`, `report_period_label`, `dynamic_lens`, `verdict_summary`<br>② `brief_teardown.md` 完整内嵌三层滚动全科表、近五季资产负债表、`calc_verify.py` 质量穿透（比率桥/归属切割/转固监测）、同业对比、结构化 Wave-1 摘要及优先直嵌 L1.5 电话会与分部 L1 原文；水合 `### 3.2` 表 B/C 自动补齐营业费用率、核心利润获现率、DSO/DIO 与存货/固定资产<br>③ 全文遵守 **中文 STE 100%**（单句 `≤60` 字且长句占比 `≤5%`、禁 `≥3` 连逗号/分号链、0「被」字、0 弱动词、0 黑话比喻夸张词）与 `Q1–Q3` 实质门 |

---

## 五、`gemini-dock` `workup --fast`（`A2-Safe`）接入剧本

### 5.1 标准编排顺序

```text
[Step 0 数据与原件复用]
  data_pipeline.py prepare <SYMBOL> --target all --reuse --out <work>/bundle.json

[Step 1 本地预编译（约 0.5–1.5s，零 LLM）]
  compile_dossier.py --bundle <work>/bundle.json --manifest <work>/manifest.json \
    --materials-dir <ir_dir> --period <PERIOD> --out-dir <work>/compiled \
    --rings 3r,risk-scan --peers <peer_bundles> --json

[Step 2 Wave 1 并发执行（严格 2-slot 上限，防第 3 槽 exit 16）]
  Parallel:
    - Agent(3R):       读 compiled/brief_3r.md       → 输出 judgment_3r.md（无工具调用）
    - Agent(RiskScan): 读 compiled/brief_risk-scan.md → 输出 judgment_risk.md（无工具调用）

  → 依次调 hydrate_report.py --ring {3r|risk-scan} --run-lint --mode local --json
  → 若任一返回 status=="need_evidence"（仅最多 1 轮）：
      compile_dossier.py --out-dir <work>/compiled --resolve-evidence ... --json
      携带 evidence_supplement.md 重跑该环 Agent 并再次 hydrate_report.py

[Step 3 Wave 2 财报拆解（注入 Wave 1 摘要防止重复推理与自相矛盾）]
  compile_dossier.py ... --rings teardown --wave1-inputs <work>/report_3r.md,<work>/report_risk.md --json
  → Agent(Teardown): 读 compiled/brief_teardown.md → 输出 judgment_teardown.md（遵循 STE 100%）
  → hydrate_report.py --ring teardown --run-lint --mode local --append-done --json
  → （同样最多允许 1 轮 need_evidence 补抽）

[Step 4 确定性跨环校核 + 汇总]
  hydrate_report.py --check-cross-ring --3r-report ... --risk-report ... --teardown-report ... --json
  → 通过后生成 00_summary / 归档
```

### 5.2 SLA 口径与边界提醒

1. **区分 Warm SLA 与 Cold SLA**：
   - **Warm SLA（原件已落盘 / `--reuse` 命中，快路径目标区间）**：去掉多轮 Explore 工具回环、改为单次推理后，Wave 1 + Wave 2 端到端目标 **~2–3 分钟**（相对原 `GOOGL` `1,904.9s / 31m45s` 基线实现 **~10× 提速**）。
   - **Cold SLA（首次联网抓取 + 首次大量 PDF 转写）**：受外部数据源网络与 PDF 解析耗时支配，仍由 `data-pipeline` V2 并发引擎承担，不纳入「推理环节 10× 加速」口径混淆统计。
2. **并发槽位约束**：保持 RFC `A2-Safe` 推荐的 **Wave 1 最多 2 并发**，勿将 Wave 2 与 Wave 1 挤入第 3 并发槽位（原基线曾实测第 3 槽出现 `exit 16`）。
3. **宿主侧 `invest-full-workup` 说明**：`invest-full-workup` 技能定义位于本仓库之外（宿主工作区编排层），若希望在通用单仓外也默认走快路径，需在 `gemini-dock` 或宿主 `invest-full-workup/SKILL.md` 单独接入手册。

---

## 六、验收实测基线与上线联调清单

### 6.1 本仓库已实测通过基线（2026-12-16）

- **静态零违规与依赖隔离**：`python3 skills/invest-shared/scripts/check_env.py` → `scanned 84 files, 0 violations, 1 optional`（`zhconv`）。
- **Python 3.10 纯标准库独立运行**：全部新增与改动业务内核与分环脚本（含 `capital_allocation.py` / `compile_ring.py` / `hydrate_ring.py`）通过 `uv run --isolated --no-project --python 3.10 python -I -B <script> --help`。
- **文档路径巡检**：`check_paths.py --all-docs` 四技能全部 `MISS=0`（`3r-framework` OK=136、`risk-scan` OK=87、`earnings-teardown` OK=108、`data-pipeline` OK=27）。
- **全仓单测（全部通过，0 failed）**：
  - `invest-shared`: **246 passed**
  - `earnings-teardown`: **308 passed**
  - `risk-scan`: **169 passed**
  - `3r-framework`: **196 passed**
  - 核心 4 skill Python 3.10 隔离沙箱合计：**919 passed**
  - `data-pipeline`: **156 passed**（全仓合计 **1075 passed**）
- **原门禁零放宽审计**：全部既有断言规则零放宽，并加固 `3r-framework` `Q2` 门禁拦截「P1 正文退化为单季切面」。
- **三市场合成样本与紧字节护栏**：`compile_dossier.py` 全量编译三环实测壁钟时间 **~0.56–0.58s**，`dossier.md` 在极端重度中文附注下仍严格封顶 **UTF-8 `≤ 24,576 B`（`≤ 24 KB`）**。

### 6.2 `gemini-dock` 上线联调验收清单（建议必跑）

1. **美股真机对照（`GOOGL` 最新季报）**：验证 `data-pipeline v0.3.0` 产出的 `SGA` / `SBC` / `PPE_net` 与清洗后 `sec_edgar` 文本进入 `compile_dossier.py`，对比原 `1,904.9s` 基线实测 Warm / Cold Wall-Clock、Token 消耗与人工盲评信息密度。
2. **A 股真机对照（`600519.SH`）**：验证十年全量预计算、`W1` 与 `W2`（STE 100%）`0 FAIL / 0 WARN` 及 `need_evidence` 1 轮触发回放。
3. **港股双币种真机对照（`00700.HK`）**：验证 `currency=CNY` / `quote_currency=HKD` 下 `valuation_params.fx` 必填阻断与 `--fx` 折算、`--check-cross-ring` 无误报以及 `H8` 电话会真实目录校验。
