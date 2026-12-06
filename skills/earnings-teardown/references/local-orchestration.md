# 作者本机编排（local-orchestration）

> **第三方与云端可跳过**。平台适配见 `../invest-shared/platform-adapters.md`；`$INVEST_TMP` 真源在 `../invest-shared/paths.py` + `platform.toml`。

## 一、查库闸门（§三 0.5 本机部分）

1. `track.py list --company <公司> --status open` 核销上期证伪条件写进报告；
2. 读 `entities/{公司}.md`（仅回写活数据/产出导航；方法论回写 `profiles/{公司}.md`）及 `raw/reports/{公司}/` 覆盖期最晚拆解以承接判据与口径（读不动即跳过不阻塞）。

## 三、配图闭环、HTML 渲染与交付渠道

- **执行者端闭环**：同一张卡内完成 `CHARTS-<TICKER>.md` 评审（细则见 `references/local-ops.md` §1.6）→ 出图 → md 回填 → vision 自查 → HTML 渲染；主会话仅抽 1–2 张图核对。
- **草稿 vs 定稿**：草稿期 MD 写 `$INVEST_TMP/scratch/` 并推 HTML 预览，**禁归档/写实体页/入台账**；定稿顺序：`raw/reports/{公司}/` → git commit → 台账入账 → 实体页回写。
- **HTML 命名与规范**：临时产物（与 MD 同主名 `{公司名}_{期间}财报拆解.html`，禁日期后缀与 `index.html`），`--theme auto` 走 `workbuddy`（判断段按 `references/rules-language.md` 写整段粗体），图片锁容器+lightbox（`../3r-framework/references/report-narrative.md`）。
- **交付命令与六坑**：
  ```bash
  python3 tools/build_report_html.py --md <草稿.md> --charts <charts.json> --md2html <md2html.py> --out-dir <产物目录> --name {公司名}_{期间}财报拆解.html --title <标题>
  ```
  必踩六坑：①命名同交付名并清旧文件 ②必传 `--asset-dir <产物目录>` ③只放大标题不改正文基字号 ④检测用 `<img[^>]*src=` ⑤**必须在仓库根目录跑** ⑥手工跑出图/渲染须 `env -u PYTHONPATH` 防宿主环境污染；渲染后删正文多余 `<h1>`、确保图片 base64 内嵌且 `外链=0、内嵌数=md引用数`、特征串 grep 非 0。
- **推送 🔀**：Hermes 原生推 HTML 附件；WorkBuddy 复制到会话工作区后 `present_files`。

## 四、查库口径与增量核验分流（§1.7）

- 只查 vault `raw/reports/{公司}/`（写入走 `ob-wiki` `wiki.py report|page|asset`，禁直写），判期看 frontmatter 非文件名日期，答复分「已覆盖最新期 / 已过期(列缺期) / 完全空白」。
- **查订正版**：交付历史报告前核对首部注记及 `$INVEST_TMP/products/{公司}/订正说明-*.md`，有订正版交付订正版并列差异。
- **≤30 天同覆盖期默认增量核验**（配方见 `references/incremental-check.md`）：①首句报已拆过+路径+基线结论 ②只核到期观察点/现价 PE/事件扫描 ③将「全篇重跑」作选项交回老板。

## 五、内联 Python 纪律 🔀 & 六、产出归档

- Hermes terminal 禁内联（写 `$INVEST_TMP/scratch/xx.py` 再跑）；WorkBuddy 长脚本亦落盘留痕。
- 双写归档与 `track.py` 唯一权威见 `../invest-shared/archiving.md`（拆解快照 `--name "{财报期}财报拆解"`；`page` 按五节归位长期判断；`frozen` 公司跳过入账；交付文末附归档路径）。

## 七、平台适配

遵循 `../invest-shared/platform-adapters.md`。
