# invest 域归档收尾共享规范（invest-shared/archiving.md）

> **唯一权威版**。临时目录 `INVEST_TMP` 真源在 `paths.py` + `platform.toml`（禁写 `/tmp`）。

## 一、双写归档（ob-wiki 唯一写入口）

```bash
cd <ob-wiki 根> && uv run python scripts/wiki.py report --company <公司名> --title "<报告标题>" --name "<固定文件名>" --file $INVEST_TMP/scratch/report.md
cd <ob-wiki 根> && uv run python scripts/wiki.py page --type entity --name <公司名> --file $INVEST_TMP/scratch/entity_update.md
```

禁手工 `cp`/`mv` 覆盖，禁拿 `/dev/null` 探路。

## 二、命名与实体页策略

- **3R / 排雷 / 专题**：固定名（`3R分析.md` / `排雷报告.md` / `<主题>.md`），重跑时旧版归入 `raw/reports/{公司}/_archive/{类型}_归档_{日期}.md`（只增不改、不进 index）。
- **财报拆解**：按期建档（`{财报期}财报拆解.md`），期内重跑旧版进 `_archive/`。
- **实体页五节活状态页**：①当前判定+证伪条件 ②跟踪台账 ③经营位置信号 ④产出导航 ⑤更新日志。**读取旧锚走查库流程，归档写入统一走 `wiki.py`（写失败跳过不阻塞交付）**。
- **快照与 HTML**：报告快照须含全文（禁摘要替代）；HTML 属临时交付物、不落 vault，不绑固定转换器或模板，按需由 Agent 直接生成单文件交付。

## 三、跟踪项入账与推送

```bash
cd <portfolio-tracker 根> && uv run python scripts/track.py add --company <公司> --content "<项>" --trigger 事件|条件|到期 [--falsifier "<阈值>"] [--due <截止日>] --source "<类型>@<日期>"
cd <portfolio-tracker 根> && uv run python scripts/track.py list --company <公司> --status open
```

推送文末附归档路径，摘要 ≤10 行，买入区间与卖出三线置顶（不给 BUY/SELL 结论）。
