# Pingbo 增量赔率缓存（feature/h5-validation）

## 已验证的数据源与响应结构

分析来源：仓库内脱敏追踪文件 `live_snapshots/pingbo_api_analysis/pingbo_api_trace_20261128_015329_924724000.jsonl`。

已观察到真实响应：

- `refreshAll=true`：`leagues[].events[]` 提供完整快照。
- `refreshAll=false`：`leagues` 可以为空，非空增量位于 `update[]`。
- `update[]` 是数组，元素结构为 `{sportId, id, seqNo, events[]}`；其中 `id` 是联赛 ID。
- 增量事件使用 `event.id`；盘口分布在 `event.periods[period].handicap[]`、`overUnder[]` 等分组。
- 真实样本中，盘口行同时出现 `oldLineId` 和新的 `lineId`。在 2026-11-27 18:02:20 的 NBA 增量样本中，112 条盘口行的 `oldLineId` 全部匹配上一快照对应盘口的旧 `lineId`。因此不能假设 `lineId` 永久稳定；增量合并必须迁移旧 key 到新 key。
- 增量事件可能没有 `periods`，只携带比赛状态/比分字段。这类事件只更新事件元数据，不能被解释为空盘口。
- 部分盘口行可能缺少某一侧赔率字段。缺失字段不能被解释为赔率清空；合并时保留原值。

脱敏真实样本裁剪保存在 `pingbo_update_real_sample.json`，包含同一赛事的前一完整快照和后续非空增量，可用于离线回归。

## 缓存规则

- 缓存按 API 路径隔离，`odds-today` 与 `odds-live` 不共享快照。
- 赛事主键为 `event_id`；盘口主键为 `(market_type, period, lineId)`。
- 增量中若提供 `oldLineId`，先查找同一盘口类型、同一 period 下的旧 key，再迁移到新 `lineId`，避免重复盘口。
- 增量只合并实际出现的赛事和盘口组；未出现的赛事、period 或盘口组不删除。
- 对部分盘口字段执行字段级合并：赔率字段未出现时保留旧值；状态字段按本次响应更新。
- `refreshAll=true` 只替换当前 API 数据源，不影响另一个 source。
- 空增量只更新 `last_response_at`、HTTP 状态和 version，不触碰赔率缓存及 `odds_updated_at`。
- 赔率更新时间比较盘口点数、双方赔率/价格、让分及 `offline/unavailable` 状态；version 与 lineId 单独变化不等于赔率变化。
- 未知 update 结构只记录诊断，不猜测新增/修改/删除语义；不会将未知结构当成空快照或删除指令。

## 尚未确认的协议边界

- 当前真实样本未发现明确的盘口删除/下架标记。不能根据某次增量未包含某个盘口就删除它；需等待明确的删除字段或页面行为证据。
- 已观察到 `offline=true, unavailable=false`，但样本未观察到 `unavailable=true`。二者的业务区别仍待真实样本验证，不合并为同一个状态。
- 目前的 `oldLineId` 证据覆盖已抓取的更新行；不能据此断言所有市场、所有版本永远都有该字段。
- 对盘口下架采用保守策略：保留最后状态与赔率记录，不自动删除；后续如确认显式下架标记，再增加定向状态转换和测试。

## 持久化与运行接入

- 实时页面响应由 `_pingbo_page_response` 解析。
- `refreshAll=false` 时使用缓存中已知 NBA 事件元数据识别稀疏 update 事件；未知事件不凭空认定为 NBA。
- `PingboFeedCache` 是实时刷新器的缓存实现；启动时从 `<out>/pingbo_market_cache.json` 恢复，收到页面响应后原子写回。
- 持久化文件只放在本地 `--out` 目录，不提交登录会话、Cookie 或 Token。
- 刷新器仍只读，不调用投注、订单、钱包或资金接口。

## 测试

运行：

```bash
python -m unittest -v test_pingbo_incremental_cache.py
python -m unittest -v test_mapper_integrity.py
```

缓存测试覆盖空增量、来源隔离、盘口级合并、状态保留、version-only 更新时间、lineId 迁移、缺失赔率字段保留、无盘口事件更新、缓存重启恢复及真实非空增量样本。

GitHub Actions 的全量测试还包含历史投注测试；这些测试目前存在独立的参数、预期值和错误消息不一致，不能将缓存专项通过表述为全项目通过。
