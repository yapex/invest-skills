# invest 域归档收尾共享规范（invest-shared/archiving.md）

> **唯一权威版**。消费者：`3r-framework` §六、`risk-scan` §十/十二、`earnings-teardown` §十二。

## 〇、临时命名空间 `INVEST_TMP`

唯一代码定义在 `paths.py` + `platform.toml`（env > 平台探测 > toml）：
- **Hermes**：`~/.hermes/cache/terminal/<agent>/invest/`（gateway 每小时清 >72h，交付物禁放）
- **WorkBuddy**：`~/.workbuddy/cache/invest/`（无自动清扫，收尾自觉清）
- 布局：标准子目录 `scratch/`（中转 `report.md`、`entity_update.md`、临时脚本 `*.py`）、`三件套_{公司}/`、域根平铺。**禁写 `/tmp`、`hermes_bg_*`**。

## 一、双写归档（ob-wiki 唯一写入口）

```bash
cd <ob-wiki 根> && uv run python scripts/wiki.py report --company <公司名> --title "<报告标题>" --name "<固定文件名>" --file $INVEST_TMP/scratch/report.md
cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name <公司名> --file $INVEST_TMP/scratch/entity_update.md
```

禁手工 `cp`/`mv` 覆盖；禁拿 `/dev/null` 探路 `wiki.py report`。

## 二、档案命名与目录策略

| 类型 | 策略 | 文件名 |
|---|---|---|
| **3R / 排雷 / 专题** | 固定名覆盖现行版，旧版进 `_archive/{类型}_归档_{日期}.md` | `3R分析.md` / `排雷报告.md` / `<主题>.md` |
| **财报拆解** | 按期建档（每期一份），期内重跑旧版进 `_archive/` | `{财报期}财报拆解.md` |

- 归档统一落 `raw/reports/{公司}/_archive/`（图片进 `assets/_archive/`），冲突自动加 `_2/_3`，只增不改、不进 index；整理用 `wiki.py archive-tidy`。
- 日期记在 frontmatter `updated`，index 链接用 `[[reports/{公司}/{固定名}|{标题}]]`。禁写废弃路径 `<旧 vault>/股票分析/`。

## 三、实体页五节活状态页

`wiki.py page` 追加后须归位合并为单一定稿状态（只记长期有效判断，季度数留快照）：①当前判定+证伪条件 ②跟踪台账（承诺｜出处｜核销） ③经营位置信号 ④产出导航 ⑤更新日志。**vault 只写不读**（写失败跳过不阻塞交付；核销走 `track.py`）。

## 四、快照完整性与 HTML 呈现

- 快照必须含逐节全文（禁摘要式快照，排雷 ≥9 节）。
- HTML 属临时交付物，不落 vault；不再绑定固定转换脚本或 HTML 模板，需要交付 HTML 时由 Agent 根据自身审美直接生成独立单文件 HTML（如含图则做好内嵌）交付即弃。

## 五、跟踪项入账与推送

```bash
cd <portfolio-tracker 根> && uv run python scripts/track.py add --company <公司> --content "<项>" --trigger 事件|条件|到期 [--falsifier "<阈值>"] [--due <截止日>] --source "<类型>@<日期>"
cd <portfolio-tracker 根> && uv run python scripts/track.py list --company <公司> --status open
```

推送文末附归档路径；MEDIA 直推成品 HTML（若有），摘要 ≤10 行，买入区间/卖出三线置顶（禁给 BUY/SELL 结论）。
