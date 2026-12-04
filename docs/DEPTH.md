# 演艺桁架安全扣件召回架构与工程深度登记

- **所属领域**：AI/ML — 搜索与推荐（多路召回与履约禁售联动）
- **服务角色**：面向舞台工程器材主管，承接巡演舞台桁架搭设配货单并输出过滤超期未探伤禁租件后的成套扣件调拨清单
- **运行依赖**：Python 3.11 纯标准库（零第三方依赖），持久化基于 SQLite WAL 与原子 JSON 导出
- **跨模块版本传播**：词典（lexicon）、目录（catalog）、限制/授权（restriction）、遥测（telemetry）四维世代号经 SQLite 台账单调推进，并在回执核验与反馈提交时严格校对

## 功能模块

| 编号 | 模块名称 | 职责摘要 | 核心文件 | 验证测试 |
| --- | --- | --- | --- | --- |
| M1 | 桁架扣件术语规整 | 统一英公制扣件别名与桁架断面简写并追踪字符区间。 | `src/scaffoldkit/rigging_parser/contracts.py`, `src/scaffoldkit/rigging_parser/truss_lexicon.py`, `src/scaffoldkit/rigging_parser/service.py` | `tests/test_rigging_parser.py` |
| M2 | 器材台账增量发布 | 处理巡演器材入退库增量暂存、并发锁签发与回滚。 | `src/scaffoldkit/truss_registry/contracts.py`, `src/scaffoldkit/truss_registry/stock_ledger.py`, `src/scaffoldkit/truss_registry/service.py` | `tests/test_truss_registry.py` |
| M3 | 探伤超期与荷载禁租 | 硬性过滤未过无损探伤或超出安全荷载的扣件批次。 | `src/scaffoldkit/load_interlock/contracts.py`, `src/scaffoldkit/load_interlock/ndt_cutoff.py`, `src/scaffoldkit/load_interlock/service.py` | `tests/test_load_interlock.py` |
| M4 | 规格与成套共现召回 | 融合规格倒排与成套搭配图谱得分并纠偏曝光位置偏置。 | `src/scaffoldkit/kit_candidates/contracts.py`, `src/scaffoldkit/kit_candidates/cooccur_recall.py`, `src/scaffoldkit/kit_candidates/service.py` | `tests/test_kit_candidates.py` |
| M5 | 疲劳周次双时点监测 | 按检测与同步双时点读取受力疲劳度并提供标称兜底。 | `src/scaffoldkit/fatigue_metrics/contracts.py`, `src/scaffoldkit/fatigue_metrics/cycle_sensor.py`, `src/scaffoldkit/fatigue_metrics/service.py` | `tests/test_fatigue_metrics.py` |
| M6 | 成套配货安全排序 | 兼顾荷载安全系数、成套完整度与融合秩次输出清单。 | `src/scaffoldkit/bundle_ranker/contracts.py`, `src/scaffoldkit/bundle_ranker/rig_selector.py`, `src/scaffoldkit/bundle_ranker/service.py` | `tests/test_bundle_ranker.py` |
| M7 | 出库交接与失效审计 | 签发绑定探伤世代的交接回执，禁租更新后拒收旧单。 | `src/scaffoldkit/handover_log/contracts.py`, `src/scaffoldkit/handover_log/rig_receipt.py`, `src/scaffoldkit/handover_log/service.py` | `tests/test_handover_log.py` |
| M8 | 舞台配货单台账与撤权换人交接 | 从 M1-M7 召回链路固化可核验配货单，断面/上限并发分别编号且只追加；授权窗口统一闸门；旧单证据逐项复核后换人交接；回执退货/故障幂等降权。 | `src/scaffoldkit/operator_auth.py`, `src/scaffoldkit/allocation_orders/contracts.py`, `src/scaffoldkit/allocation_orders/order_book.py`, `src/scaffoldkit/allocation_orders/penalty_ledger.py`, `src/scaffoldkit/allocation_orders/service.py` | `tests/test_allocation_orders.py` |

## 深度陷阱登记表

| 陷阱编号 | 业务边界与故障场景 | 处理位置 | 验证测试 |
| --- | --- | --- | --- |
| TRAP-19 | 禁售与授权有效窗口严格按左闭右开 [start, end) 判定，起止边界不误放也不误杀 | `src/scaffoldkit/load_interlock/ndt_cutoff.py` | `tests/test_load_interlock.py::TestTrussKitRestriction::test_half_open_window_boundary` |
| TRAP-23 | 目录发布与回滚校验预期世代号（乐观锁），冲突返回冲突异常，回滚时世代继续单调递增 | `src/scaffoldkit/truss_registry/service.py` | `tests/test_truss_registry.py::TestTrussKitCatalog::test_optimistic_lock_and_monotonic_restore` |
| TRAP-26 | 回执与审计快照经临时文件刷盘后原子替换写入，服务重启后可完整回读状态 | `src/scaffoldkit/handover_log/rig_receipt.py` | `tests/test_handover_log.py::TestTrussKitAudit::test_atomic_receipt_export_and_reload` |
| TRAP-35 | 回执绑定词典/目录/限制/遥测四维世代摘要，任一上游变更后沿用旧回执立即拦截 | `src/scaffoldkit/handover_log/service.py` | `tests/test_handover_log.py::TestTrussKitAudit::test_stale_receipt_rejected_after_mutation` |
| TRAP-42 | 结合词条倒排与代码编码双路召回并采用倒数秩融合（RRF）生成稳定候选集 | `src/scaffoldkit/kit_candidates/cooccur_recall.py` | `tests/test_kit_candidates.py::TestTrussKitRecall::test_dual_channel_rrf_fusion` |
| TRAP-43 | 禁售/停权规则独立于目录快照持久化，目录回滚至旧世代后不会复活已禁售项 | `src/scaffoldkit/load_interlock/service.py` | `tests/test_load_interlock.py::TestTrussKitRestriction::test_restriction_survives_catalog_restore` |
| TRAP-45 | 严格匹配无命中时按预设层级记录放宽轨迹或返回明确零结果/拒答状态码 | `src/scaffoldkit/kit_candidates/cooccur_recall.py` | `tests/test_kit_candidates.py::TestTrussKitRecall::test_zero_result_or_relaxation_trace` |
| TRAP-50 | 监测实验分组流量配比偏斜（SRM）及异常失败率，超阈值立即触发护栏告警与熔断 | `src/scaffoldkit/fatigue_metrics/cycle_sensor.py` | `tests/test_fatigue_metrics.py::TestTrussKitTelemetry::test_srm_guardrail_breach_detection` |
| TRAP-53 | 上游词典、目录、禁售或遥测任一变更均推进对应世代位并向回执与审计模块实时传播 | `src/scaffoldkit/handover_log/service.py` | `tests/test_handover_log.py::TestTrussKitAudit::test_edition_vector_propagation` |
| TRAP-54 | 脏查询、空白字符或过期凭据进入请求链时优雅退化并返回清晰可观测状态，不崩溃 | `src/scaffoldkit/rigging_parser/service.py` | `tests/test_rigging_parser.py::TestTrussKitLexicon::test_dirty_query_graceful_degradation` |
| TRAP-56 | 授权窗口与禁售窗一致按左闭右开 `[start, end)` 判定；撤销与超期在配货查询、配货单查询、回执核验、反馈、出单与交接入口统一硬拦（HTTP 403），无标识系统调用保持公开契约 | `src/scaffoldkit/operator_auth.py`, `src/scaffoldkit/http_app.py` | `tests/test_allocation_orders.py::TestAllocationOrderPipeline::test_operator_expired_or_revoked_blocks_query_and_receipt_verify` |
| TRAP-57 | 同一时刻按不同桁架断面或配货上限并发出单，即使选中同批扣件也由单调序号+nonce 分别编号；单据表只 INSERT 不 REPLACE，旧单内容与编号永不被覆盖，16 线程并发无重号 | `src/scaffoldkit/allocation_orders/service.py`, `src/scaffoldkit/allocation_orders/order_book.py` | `tests/test_allocation_orders.py::TestAllocationOrderPipeline::test_concurrent_issuance_allocates_unique_numbers` |
| TRAP-58 | 撤权后在途单换人交接不重开召回：逐项证明摘要完整性、目录存续、有效窗口、禁售/探伤约束与规则指纹；授权域世代漂移（grant 写入推进 restriction 位）不误杀实物配货证据，而新禁售命中或接收人授权失效必须拦截 | `src/scaffoldkit/allocation_orders/order_book.py`, `src/scaffoldkit/allocation_orders/service.py` | `tests/test_allocation_orders.py::TestAllocationOrderPipeline::test_handover_after_revocation_uses_provable_order_conditions` |
| TRAP-59 | 有效回执的退货/故障按稳定事件键 `(receipt,kit,kind)` 幂等落账，重试/重复 HTTP 提交不重复扣分；降权分值进入 M6 排序分（`rig_selector` 扣减）并跨重启持久生效 | `src/scaffoldkit/allocation_orders/penalty_ledger.py`, `src/scaffoldkit/bundle_ranker/rig_selector.py` | `tests/test_allocation_orders.py::TestAllocationOrderPipeline::test_valid_receipt_fault_downweights_and_retry_is_idempotent` |
