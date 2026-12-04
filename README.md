> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 演艺桁架安全扣件召回（`scaffoldkit`）

面向**舞台工程器材主管**的纯 Python 3.11 标准库后端服务，围绕**巡演舞台桁架搭设配货单**提供在线检索、目录暂存发布与回滚、禁售与窗口校验、双时点遥测兼容及回执审计能力，最终输出**过滤超期未探伤禁租件后的成套扣件调拨清单**。

## 核心特性

- **零第三方依赖**：全程仅使用 Python 3.11 标准库（`sqlite3`、`http.server.ThreadingHTTPServer`、`dataclasses`、`argparse`、`unittest`），无需联网装包。
- **持久化状态与版本传播**：内置 SQLite WAL 账本与原子 JSON 回执导出，维护 `lexicon`、`catalog`、`restriction`、`telemetry` 四维世代号。
- **双形态交互**：提供结构化 CLI 子命令与 JSON HTTP API，内置 `sample_data/baseline_seed.json` 与 `sample_data/dirty_scenario.json`。

## 模块结构

- **M1 `rigging_parser`（桁架扣件术语规整）**：统一英公制扣件别名与桁架断面简写并追踪字符区间。
- **M2 `truss_registry`（器材台账增量发布）**：处理巡演器材入退库增量暂存、并发锁签发与回滚。
- **M3 `load_interlock`（探伤超期与荷载禁租）**：硬性过滤未过无损探伤或超出安全荷载的扣件批次。
- **M4 `kit_candidates`（规格与成套共现召回）**：融合规格倒排与成套搭配图谱得分并纠偏曝光位置偏置。
- **M5 `fatigue_metrics`（疲劳周次双时点监测）**：按检测与同步双时点读取受力疲劳度并提供标称兜底。
- **M6 `bundle_ranker`（成套配货安全排序）**：兼顾荷载安全系数、成套完整度与融合秩次输出清单。
- **M7 `handover_log`（出库交接与失效审计）**：签发绑定探伤世代的交接回执，禁租更新后拒收旧单。
- **M8 `allocation_orders`（舞台配货单台账与撤权换人交接）**：从召回入口固化可核验配货单，按桁架断面/配货上限并发分别编号且旧单不覆盖；器材员授权超期/撤销统一拦截配货查询与回执核验；旧单证据复核后可换人交接；有效回执的退货/故障对扣件幂等降权。

## 快速开始

```bash
# 1. 初始化数据并检查状态
PYTHONPATH=src python3 -m scaffoldkit init-db
PYTHONPATH=src python3 -m scaffoldkit status

# 2. 执行常规查询与脏数据退化演示
PYTHONPATH=src python3 -m scaffoldkit recall-kits --query "重型快拆扣 主架" --at "2026-12-02T10:00:00Z"
PYTHONPATH=src python3 -m scaffoldkit demo-dirty

# 2b. 从召回入口为舞台出可核验配货单（种子自带 stage-officer-01/02 有效授权）
PYTHONPATH=src python3 -m scaffoldkit issue-order --query "重型快拆扣 主架" \
  --stage "主舞台" --zone "T400方架" --cap 2 --operator stage-officer-01
PYTHONPATH=src python3 -m scaffoldkit list-orders
PYTHONPATH=src python3 -m scaffoldkit handover-order --order-id "ORD-..." \
  --to-operator stage-officer-02 --at "2026-12-02T11:30:00Z"

# 3. 启动 HTTP 服务（默认端口 18245）
PYTHONPATH=src python3 -m scaffoldkit serve --host 0.0.0.0 --port 18245
```

配货单 HTTP 用法：

```bash
# 出单（不同 truss_profile / cap 即使选到同批扣件也分别编号）
curl -s -X POST http://127.0.0.1:18245/api/v1/allocation-orders \
  -H 'Content-Type: application/json' \
  -d '{"query":"重型快拆扣 主架","at":"2026-12-02T10:00:00Z","stage":"主舞台","truss_profile":"T400方架","cap":2,"operator_id":"stage-officer-01"}'
# 撤权后换人交接（响应 assessment/proven_conditions 说明旧单仍能证明的配货条件）
curl -s -X POST http://127.0.0.1:18245/api/v1/allocation-orders/ORD-.../handover \
  -H 'Content-Type: application/json' -d '{"to_operator_id":"stage-officer-02","at":"2026-12-02T11:30:00Z"}'
# 有效回执报退货故障：后续排序降权，重复提交不重复扣分
curl -s -X POST http://127.0.0.1:18245/api/v1/receipts/HND-.../feedback \
  -H 'Content-Type: application/json' -d '{"note":"SCF-602 退货故障","kit_id":"SCF-602","at":"2026-12-02T11:20:00Z"}'
```

## 运行测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
pytest -q
```

## Docker Compose 部署

```bash
docker compose up -d --build
curl -s http://127.0.0.1:18245/healthz
```

更多契约与运维细节请参阅 `docs/SPEC.md`、`docs/DEPTH.md` 与 `docs/RUNBOOK.md`。
