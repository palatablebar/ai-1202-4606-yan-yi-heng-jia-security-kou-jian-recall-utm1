# 演艺桁架安全扣件召回接口与数据契约规范

## 1. 服务定位

- **包名**：`scaffoldkit`
- **使用角色**：舞台工程器材主管
- **主业务对象**：巡演舞台桁架搭设配货单
- **主业务结果**：过滤超期未探伤禁租件后的成套扣件调拨清单
- **核心指标字段**：`safe_load_kn`（标准单位 `kN`，兼容辅助单位 `N`，换算倍率 `0.001`）
- **业务分区字段**：`truss_profile`

## 2. SQLite WAL 数据表清单

| 表名 | 角色 | 主键 / 唯一约束 |
| --- | --- | --- |
| `scf_edition_ledger` | 四维世代台账（lexicon/catalog/restriction/telemetry） | `PRIMARY KEY (scf_domain_slot)` |
| `scf_lexicon_rules` | 词典映射与生效时间窗规则 | `PRIMARY KEY (scf_rule_id)` |
| `scf_active_rigkits` | 在线主目录记录 | `PRIMARY KEY (kit_id)` |
| `scf_staged_rigkits` | 暂存待发布批次（坏行已隔离） | `PRIMARY KEY (scf_batch_id, kit_id)` |
| `scf_catalog_snapshots` | 历史目录世代全量快照 | `PRIMARY KEY (scf_generation)` |
| `scf_restriction_rules` | 禁售/停权独立约束表（不随目录回滚覆盖） | `PRIMARY KEY (kit_id, scf_win_start)` |
| `scf_telemetry_feed` | 双时点（采样/到达）遥测与实验观测流水 | 索引 `(kit_id, scf_sampled_at)` |
| `scf_issued_receipts` | 已签发回执与四维世代摘要台账 | `PRIMARY KEY (scf_receipt_id)` |
| `scf_runtime_state` | 授权凭据、Schema 版本与熔断开关状态 | `PRIMARY KEY (scf_state_key)` |
| `scf_allocation_orders` | M8 舞台配货单（不可覆盖出单，序号唯一） | `PRIMARY KEY (scf_order_id)`、`UNIQUE (scf_order_seq)` |
| `scf_order_handover_events` | 撤权后换人交接事件与旧单证据评估快照 | `PRIMARY KEY (scf_handover_id)` |
| `scf_kit_penalties` | 有效回执退货/故障降权事件（事件键幂等） | `PRIMARY KEY (scf_penalty_id)`、`UNIQUE (scf_event_key)` |

## 3. HTTP API 端点与状态码

- `GET /healthz` → `200 OK`：返回 WAL 模式、各表计数、四维世代与熔断状态。
- `GET /routes` → `200 OK`：返回全部已注册路由清单。
- `GET /api/v1/editions` → `200 OK`：返回当前四维世代号与有效 Schema。
- `GET|POST /api/v1/kits` → `200 OK`：执行主查询，返回 `approved_kits`、词典解析、可见性决策、召回轨迹、遥测摘要及绑定世代的 `receipt`。
- `POST /api/v1/lexicon` → `200 OK` / `400 Bad Request`：写入或更新词典规则并递增 `lexicon` 世代。
- `POST /api/v1/catalog/stage` → `200 OK`：校验待发布批次，合法行写入暂存表，非法行原样返回至 `rejected`。
- `POST /api/v1/catalog/publish` → `200 OK` / `409 Conflict`：校验 `expected_generation` 乐观锁后签发新世代。
- `POST /api/v1/catalog/restore` → `200 OK` / `409 Conflict`：按历史快照恢复主目录并继续递增目录世代号，保留独立禁售约束。
- `POST /api/v1/restrictions` / `POST /api/v1/grants` / `POST /api/v1/telemetry` → `200 OK`：分别推进 `restriction` / `telemetry` 世代。
- `GET /api/v1/receipts/<receipt_id>` → `200 OK`（有效） / `409 Conflict`（世代已漂移） / `404 Not Found`。可带 `user_id`/`operator_id` 查询参数或 `X-Operator-Id` 头做器材员授权闸门；授权超期（`at >= win_end`）或 `revoked=true` → `403 Forbidden`（`SCF_OPERATOR_AUTH_EXPIRED` / `SCF_OPERATOR_REVOKED`）。
- `POST /api/v1/receipts/<receipt_id>/feedback` → `200 OK` / `409 Conflict`（陈旧回执拦截） / `403 Forbidden`（器材员授权失效）。请求体可含 `kit_id`、`report_type`（`return`/`fault`/`return_fault`）或 `reports:[{kit_id,kind}]`，备注中的“退货/故障/SCF-xxxx”同样解析；命中的扣件写入 `scf_kit_penalties` 并在后续排序中扣分，同一 `(receipt,kit,kind)` 事件重试只记一次。`POST /api/v1/receipts/<receipt_id>/reports` 为其结构化别名。
- `GET|POST /api/v1/allocation-orders`（别名 `/api/v1/orders`、`/api/v1/picking-orders`、`/api/v1/dispatch-orders`）：`POST` 从既有召回链路按 `query`、`stage`、`truss_profile`/`zone`（桁架断面）、`cap`/`limit`（配货上限）与可选 `operator_id` 签发配货单；同一时刻不同断面/上限（即使选中同批扣件）各自分配 `ORD-<时间>-<序号>-<nonce>` 单号并追加落库，旧单永不覆盖。响应含 `order`、`verification`（六项配货条件评估）、绑定 `receipt` 与排序结果。`GET` 支持 `stage`/`truss_profile`/`operator_id`/`status` 过滤。
- `GET /api/v1/allocation-orders/<order_id>` → `200 OK`（回读+实时核验） / `404 Not Found` / `403 Forbidden`。
- `POST /api/v1/allocation-orders/<order_id>/verify` → `200 OK`：重算单据摘要并复核台账存续、有效窗口、禁售/探伤约束与规则指纹，返回 `transferable` 与 `proven_conditions`。
- `POST /api/v1/allocation-orders/<order_id>/handover` → `200 OK`（换人交接成功，追加交接事件并更新持有人） / `403 Forbidden`（接收人授权超期/撤销/无凭据） / `409 Conflict`（旧单已无法证明必要配货条件，响应带 `assessment`） / `404 Not Found`。请求体含 `to_operator_id`（或 `new_operator_id`/`operator_id`）、`at`、`note`。
- `GET /api/v1/allocation-orders/<order_id>/handover-events` → `200 OK`：交接事件链。
- `POST /api/v1/kits` 增加可选 `issue_order: true`（或 `create_allocation_order`）与 `stage`，在同一召回结果上直接固化配货单并在响应中返回 `allocation_order`；GET `/api/v1/kits` 支持 `issue_order=1`。

## 4. CLI 子命令约定

- `python3 -m scaffoldkit init-db [--force]`：建表并幂等装载 `sample_data/baseline_seed.json`。
- `python3 -m scaffoldkit status`：打印当前数据库状态与四维世代。
- `python3 -m scaffoldkit recall-kits --query "..." [--at ...] [--zone ...]`：执行单次查询并输出结构化 JSON。
- `python3 -m scaffoldkit demo-dirty`：一键演示脏查询退化、零结果轨迹与坏行隔离。
- `python3 -m scaffoldkit stage / publish / restore / verify-receipt / feedback`：直接从终端验证目录发布、回滚与回执防漂移。
- `python3 -m scaffoldkit issue-order --query "..." [--stage 舞台] [--zone T400方架] [--cap N] [--operator uid] [--at ...]`：从召回入口签发可核验配货单（别名 `allocate`）。
- `python3 -m scaffoldkit list-orders [--stage ...] [--zone ...] [--operator ...]`：列出配货单（别名 `orders`）。
- `python3 -m scaffoldkit verify-order --order-id ORD-... [--operator uid]`：核验配货单证据条件（别名 `check-order`）。
- `python3 -m scaffoldkit handover-order --order-id ORD-... --to-operator uid [--note ...] [--at ...]`：撤权后换人交接（别名 `handover`）。
- `python3 -m scaffoldkit report-fault --receipt-id HND-... --kit-id SCF-601 --kind fault|return|return_fault`：对有效回执登记退货/故障降权（重试幂等）。
- `verify-receipt` 与 `feedback` 新增 `--user-id`/`--at`：器材员授权超期或撤销时以退出码 2 输出 `SCF_OPERATOR_AUTH_EXPIRED`/`SCF_OPERATOR_REVOKED` 结构化错误。
