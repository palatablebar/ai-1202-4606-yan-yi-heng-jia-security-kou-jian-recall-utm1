# 演艺桁架安全扣件召回运行与验收手册

## 1. 本地直接运行（零装包）

```bash
PYTHONPATH=src python3 -m scaffoldkit init-db --force
PYTHONPATH=src python3 -m scaffoldkit status
PYTHONPATH=src python3 -m scaffoldkit recall-kits --query "重型快拆扣 主架" --at "2026-12-02T10:00:00Z"
PYTHONPATH=src python3 -m scaffoldkit demo-dirty
```

## 2. 本地测试验证

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
pytest -q
```

## 3. 容器化启动与重启持久化检查

```bash
docker compose up -d --build
curl -s http://127.0.0.1:18245/healthz
curl -s http://127.0.0.1:18245/routes
docker compose restart
curl -s http://127.0.0.1:18245/api/v1/editions
docker compose down -v --remove-orphans
```

## 4. 常见问题排查

- **409 冲突（目录发布或回滚失败）**：先请求 `GET /api/v1/editions` 获取最新 `catalog` 世代号，再填入 `expected_generation`。
- **409 陈旧回执（反馈被拒）**：词典、目录、禁售约束或遥测读数之一发生过更新，需重新调用 `/api/v1/kits` 获取新回执。
- **403 器材员授权被拦（`SCF_OPERATOR_AUTH_EXPIRED` / `SCF_OPERATOR_REVOKED` / `SCF_OPERATOR_GRANT_NOT_FOUND`）**：通过 `POST /api/v1/grants` 核对 `user_id` 的 `win_start/win_end`（左闭右开）与 `revoked`；配货查询（`/api/v1/kits`、`/api/v1/allocation-orders`）、回执核验（`/api/v1/receipts/<id>` 的 `user_id` 参数或 `X-Operator-Id` 头）、出单与交接都会执行同一闸门。种子内置 `stage-officer-01/02`（有效）、`officer-expired-01`（超期）、`officer-revoked-01`（撤销）可供演练。
- **撤权后在途单换人交接返回 409 `SCF_ORDER_HANDOVER_BLOCKED`**：响应 `assessment.conditions` 列出旧单仍能/不能证明的配货条件（摘要完整性、目录存续、有效窗口、禁售/探伤约束、规则指纹）。若 `LINE_RESTRICTION_CLEAR` 或 `RESTRICTION_RULES_FINGERPRINT_MATCH` 失败，说明旧单选中的扣件已命中新约束，需重新召回出单；仅授权世代位因 grant 写入而漂移不阻断交接。接收人自身授权失效则返回 403。
- **退货/故障降权未生效或怀疑重复扣分**：反馈必须绑定世代仍有效的回执；同一 `(receipt_id, kit_id, kind)` 事件键只落一条 `scf_kit_penalties`，重复反馈返回 `penalties_deduped`。可用 `python3 -m scaffoldkit report-fault ...` 或 `GET /api/v1/allocation-orders` 后的再次 `/api/v1/kits` 观察 `penalty_adjustment` 与排序换位。
- **SQLite 路径覆盖**：通过环境变量 `SCAFFOLDKIT_DB_PATH` 或命令行 `--db` 指定独立数据文件路径。

## 5. 配货单端到端演练

```bash
PYTHONPATH=src python3 -m scaffoldkit init-db --force
PYTHONPATH=src python3 -m scaffoldkit issue-order --query "重型快拆扣 主架" \
  --stage "主舞台" --zone "T400方架" --cap 2 --operator stage-officer-01
PYTHONPATH=src python3 -m scaffoldkit list-orders
PYTHONPATH=src python3 -m scaffoldkit verify-order --order-id "ORD-..."
PYTHONPATH=src python3 -m scaffoldkit handover-order --order-id "ORD-..." \
  --to-operator stage-officer-02 --at "2026-12-02T11:30:00Z"
PYTHONPATH=src python3 -m scaffoldkit report-fault --receipt-id "HND-..." \
  --kit-id SCF-602 --kind return_fault --at "2026-12-02T11:40:00Z"
```

并发编号与持久化由 `tests/test_allocation_orders.py` 覆盖（含 12/16 线程并发、重启回读与 HTTP 403/409 映射）。
