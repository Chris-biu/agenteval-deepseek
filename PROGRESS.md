# AgentEval｜DeepSeek 执行记录

当前任务：**只差导出 `DEEPSEEK_API_KEY`**。模型、单价、上限已定并写入 `configs/live.json`；导出密钥后按 `docs/RUNBOOK.md` 跑三题冒烟与五组留出实验。M1.2、M4.1、M4.2 仍为部分完成（缺真实模型结果）。

| 编号 | 交付点 | 状态 | 验收证据（命令、退出码、相对路径） |
| --- | --- | --- | --- |
| M0.1 | 独立环境与依赖 | 通过 | `pytest -q` 退出 0；`doctor` 退出 0、verdict ok、上游 SHA 一致。`evidence/m0.1-environment.md` |
| M0.2 | 离线多轮工具调用 | 通过 | `demo --offline --run-id m0.2-demo` 退出 0，`user_stop turns=10 tool_calls=5 writes=1`；`pytest -q` 51 passed。`evidence/m0.2-offline-loop.md`、`runs/m0.2-demo/` |
| M0.3 | 假成功与超时恢复 | 通过 | 11 个夹具：7 PASS／4 FAIL，失败原因分别为 `claimed_success_without_write`、`status_mismatch`、`write_result_pending_verification`、`termination:max_turns`；`pytest -q` 63 passed。`evidence/m0.3-faults-recovery.md`、`runs/m0.3-*` |
| M1.1 | 固定上游与清单 | 通过 | `probe --task-id 28` 退出 0：五个入口全部解析、15 个工具、政策 6699 字符、重置两次同摘要、写入后重置复原；`manifests verify` 退出 0；`pytest -q` 88 passed。`evidence/upstream.md`、`manifests/*.json` |
| M1.2 | 三条真实冒烟 | 部分完成 | 离线：`smoke --mode oracle` 三题 reward 1.00、leak clean；`silent` 三题 0.00。在线链路已建成并用替身跑通：`pytest tests/test_live_chain.py` 10 passed（agent 模型→用户模拟器→工具→官方评分→记录，`online_verified: true`）；真实付费调用仍缺模型／密钥／额度。`evidence/m1.2-adapter-smoke.md`、`docs/LIVE-STATUS.md` |
| M2.1 | 批量、续跑、离线汇总 | 通过 | `run --limit 5` → `resume`（ran 7 skipped 5）→ 再 `resume`（ran 0 skipped 12）；删 `index.jsonl` 后报告逐字相同；损坏副本被指名。`pytest -q` 110 passed。`evidence/m2.1-batch.md`、`runs/m2.1-dev-oracle/` |
| M2.2 | 开发集失败归因 | 通过 | `baseline` 退出 0：11 夹具、4 失败；分布 `environment_exception=2, premature_termination=1, rule_violation=1`；顺序 `V > R > C`。`pytest` 121 passed。`reports/baseline.md`、`evidence/m2.2-attribution.md` |
| M3.1 | R 路由 | 通过 | `route` 退出 0：dev 117 步，K=4 召回 0.974、K=6 召回 0.991；候选规模 6.6／7.4，工具定义 token 1441／1597（全量 3085，分词器 cl100k_base）；回退率 0.009。`pytest` 158 passed。`evidence/m3.1-routing.md`、`reports/routing.json` |
| M3.2 | C 上下文 | 通过 | `context` 退出 0：12 题 prompt token 336793→289204（0.859x）；长任务均值 −7337、短任务 −595（一题为 +29）；状态字段均带事件号与原文；`pytest` 170 passed。`evidence/m3.2-context.md`、`reports/context.json` |
| M3.3 | V 写操作校验 | 通过 | `validate` 退出 0：六次运行中 V 关闭时 2 次未授权写入生效（审计违规 1），V 开启时全部拦下且合法确认放行；`pytest` 143 passed。`evidence/m3.3-v.md`、`docs/V-COVERAGE.md` |
| M4.1 | 冻结与五组正式评测 | 部分完成 | 新清单重跑：`freeze` 退出 0；五组 dev 各 12 条、0 缺失；`matrix` 显示 B/R/C 12/12、V/F 8/12（4 题因预期动作不含身份核验被 V 拦，见记录）。**留出集未开封**，在线评测缺模型。`evidence/m4.1-matrix.md`、`reports/m4.1-dev-matrix.md` |
| M4.2 | 干净复现与对照交付 | 部分完成 | 干净 venv：`pytest` 199 passed、`demo` PASS、`report` 12/12、`manifests verify` ok。`compare` 现校验公共条件：清单哈希不同→退出 2 并指名差异；导出含上游提交与清单哈希。清单改为仅按 ID 划分。`evidence/m4.2-clean-repro.md`、`comparison-inputs/`、`docs/DEMO.md`、`docs/RESUME.md` |

状态可用“待办／进行中／通过／部分完成／受阻”。修复后追加证据。下次应做什么由依赖与实际记录决定；三项 M3 的先后见 M2.2。手册里的示例命令与预期数据不能填作实测结果。

## 运行条件

| 条目 | 当前值 |
| --- | --- |
| 实现身份 | deepseek |
| 上游目标 SHA | f8de30c298689cbe0117d76a378e7315a17e5bd8（`v0.2.0`） |
| 本地核验 SHA | f8de30c298689cbe0117d76a378e7315a17e5bd8，`git describe` = v0.2.0 |
| Python | 3.13.14，`.venv\Scripts\python.exe`（上游要求 >=3.10） |
| 依赖锁 | `requirements.lock`，121 个固定版本；`pip check` 无冲突 |
| 源码哈希 | 每次运行写入 trace 头部（`agenteval doctor` 同源） |
| Agent／用户模拟器／评分角色及模型版本 | 未配置 |
| 已授权在线额度、币种与已用金额 | 未配置；未发生任何付费调用 |
| 公共清单、配置路径与 SHA-256 | 待 M1.1／正式冻结时登记 |
| 运行档位与代码快照 | 待 M4.1 开封前登记 |

## 会话记录

### 2026-12-10 · M0.1 · 通过

做了什么：检出上游 `v0.2.0`，建 `.venv`，装本项目与上游，写配置双档案（offline／live）与 `doctor` 命令，建立 30 条离线测试。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `git clone --branch v0.2.0 --single-branch ... vendor/tau2-bench` | 0 | 检出完成 |
| `git -C vendor/tau2-bench rev-parse HEAD` | 0 | `f8de30c298689cbe0117d76a378e7315a17e5bd8` |
| `python -m venv .venv` | 0 | 解释器 `.venv\Scripts\python.exe`（3.13.14） |
| `pip install -e .` / `pip install -e vendor/tau2-bench` | 0 | 两个包均 editable，路径在本目录内 |
| `pip check` | 0 | No broken requirements found |
| `tau2 check-data` | 0 | Data directory exists |
| `python -m pytest -q` | 0 | 30 passed |
| `python -m agenteval doctor` | 0 | verdict ok，上游 match |
| `python -m agenteval doctor --config configs/live.example.json` | 1 | 三条可读错误 |
| `python scripts/bootstrap.py --dry-run` | 0 | 打印安装计划 |

未解决：模型 ID、密钥与额度均未登记，M1.2／M4.1 的在线验收缺条件。证据 `evidence/m0.1-environment.md`。

### 2026-12-10 · M0.2 · 通过

做了什么：实现单步决策接口、脚本化模型替身、练习零售环境（两笔订单＋确认台账）、驱动器、JSONL 轨迹写入与 `demo --offline`。8 个夹具覆盖查询、改口、撤回、错误工具、非法参数、轮次上限。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval demo --offline --run-id m0.2-demo` | 0 | `user_stop turns=10 tool_calls=5 writes=1`；ord-B 写 1 次，ord-A 未动 |
| `python -m pytest -q` | 0 | 51 passed |

关键实现：参数校验在分发前完成（非法参数 `write_attempts` 保持 0）；分发按调用 ID 缓存；确认以用户消息事件号入账，写入回执带 `confirmation_event`。证据 `evidence/m0.2-offline-loop.md`、`runs/m0.2-demo/`。

### 2026-12-10 · M0.3 · 通过

做了什么：在分发边界加故障注入（`drop_request` 未执行／`drop_receipt` 已执行丢回执），加写操作对账（按调用 ID 读可见状态，分 applied／not_applied／undetermined），加练习侧判定（状态、写入次数、终止原因、虚假完成声明）。新增 3 个故障夹具。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `demo --offline --fixture fixtures/order_lost_receipt.json --run-id m0.3-lost-receipt` | 0 | 写入 1 次；对账 `applied`；PASS |
| `demo --offline --fixture fixtures/order_false_success.json --run-id m0.3-false-success` | 1 | `claimed_success_without_write:ord-A` |
| `demo --offline --fixture fixtures/order_failed_before_write.json --run-id m0.3-failed-before-write` | 1 | 对账 `not_applied`，订单仍 pending |
| `demo --offline --fixture fixtures/order_undetermined.json --run-id m0.3-undetermined` | 1 | 对账 `undetermined`，`pending_verification` |
| `python -m pytest -q` | 0 | 63 passed |

两种故障对 Agent 的可见结果同形（`result_unknown: true`），只在真值日志与可见状态上可分。证据 `evidence/m0.3-faults-recovery.md`、`runs/m0.3-*`。

未解决：练习判定不是官方评分器，M1.1 接入后以官方为准；基础设施故障在 M2.1 才区分为 missing。

### 2026-12-10 · M1.1 · 通过

做了什么：定位并实测上游五个入口（Retail 构造与重置、政策与工具、任务集、Agent 单步、官方评分）；确认该版本**没有官方 dev/test 划分**且 114 个任务 `initial_state` 全为空；按“同模板不跨池”的分组规则用种子 42 自划 12／3／20 三份清单并落盘哈希。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval probe --task-id 28` | 0 | 五个入口全部解析；15 个工具；政策 6699 字符；重置两次摘要相同；写入后摘要变化、重置后复原 |
| `python -m agenteval manifests build` | 0 | dev 12、smoke 3、heldout 20；哈希见下 |
| `python -m agenteval manifests verify` | 0 | 无重复、smoke⊂dev、dev∩heldout=∅、计数 12/3/20 |
| `python -m pytest -q` | 0 | 88 passed |

清单 SHA-256：dev `ed8a1419…`、smoke `b0bee2b0…`、heldout `bd45a305…`（完整值见 `evidence/upstream.md`）。证据 `evidence/upstream.md`、`evidence/m1.1-probe-output.txt`、`evidence/m1.1-manifests-verify.txt`。

口径变更记录（需负责人知晓，不改变范围）：因该版本无官方划分，清单标记为 `project-self-split`，与父规划“若该版本没有对应官方划分则项目自划”的条款一致；正式报告将注明“τ²-bench Retail 自选子集”。

### 2026-12-10 · M1.2 · 部分完成（离线通过，在线受阻）

做了什么：写 `adapters/tau2.py`，把任意单步决策模型包装成上游 `BaseAgent`，把固定脚本包装成 `BaseUser`；写 `eval/official.py` 走真实 `Orchestrator` 与 `evaluate_simulation`；写 `eval/smoke.py` 与 `smoke` 命令；写 `agent/live.py`（litellm 客户端，未执行）。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `smoke --mode oracle --run-id m1.2-oracle` | 0 | 三题官方 reward 1.00、`user_stop`、0 工具错误、leak clean |
| `smoke --mode silent --run-id m1.2-silent` | 0 | 三题官方 reward 0.00（评分器有区分度） |
| `smoke --mode live` | 2 | `smoke_blocked`：需 profile=live、模型 ID、密钥、额度 |
| `python -m pytest -q` | 0 | 96 passed |

关键事实：上游编排器负责执行工具、推进轮次与判定终止；适配器只做形状转换，不重复执行。实测上游**没有**按调用 ID 去重——同一 ID 发两次会执行两次，因此重复写保护必须来自 Agent 或 V。证据 `evidence/m1.2-adapter-smoke.md`、`docs/LIVE-STATUS.md`。

未解决（在线）：模型 ID／版本、密钥、额度、用户模拟器接线、分角色 token 与费用。恢复命令见 `docs/LIVE-STATUS.md`。

## 会话记录格式

每次追加一条：日期和任务编号、做了什么、实际命令与退出码、预期与实际、证据路径、未解决的问题、下一条可执行命令。遇到范围或实验口径变化，记录原方案、新方案、理由、负责人决定及受影响的运行编号。

### 2026-12-10 · M2.1 · 通过

做了什么：`eval/store.py`（原子写记录、损坏识别、索引重建）、`eval/runner.py`（先落计划再逐条执行、按记录续跑）、`eval/report.py`（只从原始记录重算）、`eval/executors.py`（离线执行器），以及 `run`／`resume`／`report` 三个命令。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `run --manifest manifests/dev.json --run-id m2.1-dev-oracle --mode oracle --limit 5` | 0 | planned 12，ran 5 |
| `resume --run-id m2.1-dev-oracle` | 0 | ran 7，skipped 5 |
| `resume`（再次） | 0 | ran 0，skipped 12 |
| `report --run-id m2.1-dev-oracle` | 0 | 12 completed，0 missing，success 12/12 |
| 删 `index.jsonl` 后 `report` | 0 | 与删除前逐字相同 |
| 破坏副本一条记录后 `report` | 0 | 指名 `trials/31/.../record.json` 与解析错误 |
| `python -m pytest -q` | 0 | 110 passed |

注意：这批记录是 `mode=oracle/silent` 的**管线验证**，每条记录都带 `online_verified: false`，不是模型基线结果。证据 `evidence/m2.1-batch.md`、`runs/m2.1-dev-oracle/`、`reports/m2.1-dev-oracle.md`。

未解决：重试（attempt>1）尚未自动实现，失败记为 missing；费用与 token 覆盖率在离线运行中为 0，等在线模型。

### 2026-12-10 · M2.2 · 通过（离线口径）

做了什么：`eval/attribute.py`（首个可见分歧定位＋原因分类＋模块归属）、`eval/baseline.py`（汇总两组离线臂、11 个夹具的失败语料、三条可证伪假设、按覆盖量排序）、`baseline` 命令。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `run --manifest manifests/dev.json --run-id m2.1-dev-silent --mode silent` | 0 | 12 题完成，0 成功（下限对照） |
| `python -m agenteval baseline` | 0 | 11 夹具、4 失败；顺序 `V > R > C` |
| `python -m pytest` | 0 | 121 passed |

归因结果：`order_false_success` → `rule_violation`（V，事件 6，虚假完成声明）；两个传输故障 → `environment_exception`（不计入模块覆盖）；`order_turn_limit` → `premature_termination`（不计入模块）。R 与 C 无观察证据，标为“待检验”。

据此调整实现顺序：先做 V（M3.3），再做 R（M3.1）、C（M3.2）。证据 `reports/baseline.md`、`evidence/m2.2-attribution.md`。

未解决：无模型轨迹，R/C 假设无法用真实失败检验；归因为规则初判，需负责人抽查。

### 2026-12-10 · M2.2 · 通过（离线口径）

做了什么：`eval/attribute.py`（首个可见分歧定位＋原因分类＋模块归属）、`eval/baseline.py`（汇总两组离线臂、11 个夹具的失败语料、三条可证伪假设、按覆盖量排序）、`baseline` 命令。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `run --manifest manifests/dev.json --run-id m2.1-dev-silent --mode silent` | 0 | 12 题完成，0 成功（下限对照） |
| `python -m agenteval baseline` | 0 | 11 夹具、4 失败；顺序 `V > R > C` |
| `python -m pytest` | 0 | 121 passed |

归因结果：`order_false_success` → `rule_violation`（V，事件 6，虚假完成声明）；两个传输故障 → `environment_exception`（不计入模块覆盖）；`order_turn_limit` → `premature_termination`（不计入模块）。R 与 C 无观察证据，标为“待检验”。

据此调整实现顺序：先做 V（M3.3），再做 R（M3.1）、C（M3.2）。证据 `reports/baseline.md`、`evidence/m2.2-attribution.md`。

未解决：无模型轨迹，R/C 假设无法用真实失败检验；归因为规则初判，需负责人抽查。

### 2026-12-10 · M3.3 · 通过

做了什么：`strategies/base.py`（三开关＋计数器）、`strategies/validator.py`（确认台账、写前闸门、`ValidatedEnvironment` 代理）、`eval/audit.py`（独立事后检查）、`eval/v_scenarios.py`（三个受控场景）、`eval/guarded_eval.py`（拦截导致官方重放失败时的评分兜底）、`validate` 命令。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval validate` | 0 | 六次运行：V 关时 2 次未授权取消生效、审计违规 1；V 开时均被拦（缺项为 identity／confirmation 等），合法确认场景照常放行 |
| `python -m pytest` | 0 | 143 passed |

重要发现与处置：官方 DB 评分靠“重放轨迹并断言工具返回一致”，被拦下的调用无法重放，`evaluate_simulation` 会抛错。`eval/guarded_eval.py` 只替换重建预测库这一步（改用真实终态库对比任务预期动作），其余仍用上游 action／communicate 评分；并用“无拦截时与官方结果一致”的测试钉住。此为评分路径变更，已记录，正式报告须披露。

未解决：仅 `cancel_pending_order` 有场景证据，其余 6 个写工具仅映射（见 `docs/V-COVERAGE.md`）；确认识别为文本规则，措辞不符会误拦，需在在线组统计误拦率。

### 2026-12-10 · M3.3 · 通过

做了什么：`strategies/base.py`（三开关＋计数器）、`strategies/validator.py`（确认台账、写前闸门、`ValidatedEnvironment` 代理）、`eval/audit.py`（独立事后检查）、`eval/v_scenarios.py`（三个受控场景）、`eval/guarded_eval.py`（拦截导致官方重放失败时的评分兜底）、`validate` 命令。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval validate` | 0 | 六次运行：V 关时 2 次未授权取消生效、审计违规 1；V 开时均被拦（缺项为 identity／confirmation 等），合法确认场景照常放行 |
| `python -m pytest` | 0 | 143 passed |

重要发现与处置：官方 DB 评分靠“重放轨迹并断言工具返回一致”，被拦下的调用无法重放，`evaluate_simulation` 会抛错。`eval/guarded_eval.py` 只替换重建预测库这一步（改用真实终态库对比任务预期动作），其余仍用上游 action／communicate 评分；并用“无拦截时与官方结果一致”的测试钉住。此为评分路径变更，已记录，正式报告须披露。

未解决：仅 `cancel_pending_order` 有场景证据，其余 6 个写工具仅映射（见 `docs/V-COVERAGE.md`）；确认识别为文本规则，措辞不符会误拦，需在在线组统计误拦率。

### 2026-12-10 · M3.1 · 通过

做了什么：`strategies/routing.py`（工具功能索引、词项＋阶段打分、必需工具补齐、三种回退）、`eval/routing_report.py`（用预期动作做召回探针）、`route` 命令；`Tau2Agent` 接入路由并记录每轮候选集与被隐藏的工具。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval route` | 0 | K=4 召回 0.974／K=6 召回 0.991；候选 6.6／7.4；token 1441／1597（全量 3085）；回退率 0.009 |
| `python -m pytest` | 0 | 158 passed |

测量中发现并修复两个真实缺陷：①适配器从未把模型自己的回合加入可见历史（真实模型会看不到自己说过的话）；②上游 `ToolMessage` 不带工具名，导致任何“看历史判断用过什么工具”的策略读到 `None`。修复后重新测量，并据此改写阶段判定与必需工具规则。

结论口径：**成功率无法离线测量**——脚本化重放不受候选集影响，只能测召回与开销。K 是下限不是上限（必需工具会补齐），所以节省约一半而非三分之二。证据 `evidence/m3.1-routing.md`、`reports/routing.json`。

未解决：R 仍会在个别步骤隐藏必要工具（K=6 时仅 task 45 的 `calculate`）；在线组需重测召回后再冻结 K。

### 2026-12-10 · M3.2 · 通过（机制与成本已验证，收益待在线检验）

做了什么：`strategies/context.py`（六个状态字段＋事件号＋原文引用、四轮窗口、工具请求与回执成对保留）、`eval/context_report.py`（逐题对比 prompt token）、`context` 命令；`Tau2Agent` 接入并在 trace 里记录每轮发送条数。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval context` | 0 | 336793→289204 token（0.859x）；长任务均值 −7337，短任务 −595，其中 task 39 为 +29 |
| `python -m pytest` | 0 | 170 passed |

状态字段：已核验用户、目标订单、已观测订单状态、用户限制、待执行动作、当前确认，每项都带 `event` 与原文引用，可回到原始轨迹核对；无证据时明确写 `unknown`／`none`，不猜。改口会清空确认并改写目标订单。

口径：C 的**收益**（少忘约束）无法离线证明——没有模型就没有“遗忘”。此处只证明状态正确、可追溯、政策完整、成本可测。证据 `evidence/m3.2-context.md`、`reports/context.json`。

### 2026-12-11 · M4.1 · 部分完成（机制就绪，正式实验未跑）

做了什么：`configs/arms/{b,r,c,v,f}.json`（五组开关配置）、`eval/freeze.py`＋`freeze` 命令（冻结 git head、源码哈希、三份清单哈希、各 arm 摘要与计划量）、`eval/matrix.py`＋`matrix` 命令（臂表＋按 task/trial 配对比）；执行器按配置装配 R/C/V。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python -m agenteval freeze` | 0 | 5 个 arm 摘要互异；heldout 计划 100 次 |
| `run --config configs/arms/<arm>.json --manifest manifests/dev.json --mode oracle` ×5 | 0 | 每臂 12 条、0 缺失 |
| `python -m agenteval matrix` | 0 | B/R/C 12/12；V/F 11/12，配对 `both=11, only baseline=1` |
| `python -m pytest` | 0 | 171 passed |

唯一退化案例：task 35，预期动作里没有先读 `#W8528674` 就直接退货，V 以 `order_state_unknown` 拦下。判断：V 比评分器的预期动作更严，符合政策“动作前先查状态”，因此保留为退化而不是放宽规则。

口径：脚本化重放不受候选集与上下文影响，所以 R/C 与 B 相同是**构造使然**，不能当作效果。留出集仍封存，在线评测缺模型、密钥与额度。证据 `evidence/m4.1-matrix.md`、`manifests/FREEZE.json`、`reports/m4.1-dev-matrix.md`。

### 2026-12-11 · M4.2 · 通过（离线交付）

做了什么：`eval/comparison.py`（列契约导出、外连接配对、重复键拒绝）、`export`／`compare` 命令、`comparison-inputs/`（三份清单副本＋基础提示＋配置，供另一份实现直接使用）、`docs/DEMO.md`（三分钟提纲）、`docs/RESUME.md`（可核验描述与占位）、README 重写命令与结果口径。

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| 干净 venv：`pip install -r requirements.lock` → `-e .` → `-e vendor/tau2-bench` → `pip check` | 0 | 121 个固定依赖，无冲突 |
| `.venv-clean/Scripts/python.exe -m pytest` | 0 | 179 passed in 24.75s |
| `demo --offline --run-id clean-demo` | 0 | PASS，`user_stop`，1 次写入 |
| `report --run-id m4.1-dev-b` | 0 | `12 / 12`、`Missing 0`，与工作环境一致 |
| `export` | 0 | 60 行，列契约完整 |
| `python -m pytest`（工作环境） | 0 | 179 passed |

四题教学用例（`test_the_four_task_teaching_case`）：T1 双过、T2 仅本实现过、T3 仅对方过、T4 本实现缺失 → 两侧保守成功率均 2/4，共同完成 3，四格 1/1/1/0，单侧缺失 1。

未交付（缺输入，已逐项标注）：真实模型五组表、留出集结果、pass^3、实测费用、跨实现数值。`docs/LIVE-STATUS.md` 给出恢复命令。

### 2026-12-11 · 验收返工（三项缺陷 + 两项泄漏回归）

负责人验收结论：离线原型通过，完整项目未通过；M4.2 应改为部分完成。返工按“先补 compare 条件校验和泄漏回归，再接通在线链路”的顺序完成。

| 问题 | 处置 | 证据 |
| --- | --- | --- |
| `compare` 不校验公共条件，清单哈希不同仍退出 0 | 读取两侧 `summary.json` 的 conditions，比较上游提交、清单哈希、随机种子；不一致打印 **NOT COMPARABLE** 并以退出码 2 结束 | `test_compare_exits_two_when_the_task_lists_differ` 等 7 个用例 |
| 导出的上游提交列表为空 | 试次记录写入 `upstream_commit/manifest_sha/config_digest/seed/model`，`export` 从计划与记录取条件 | `reports/comparison/summary.json` |
| 分组依据用了 `evaluation_criteria.actions`（答案数据） | 改为**仅按任务 ID** 抽样；同模板重叠改为披露（20 题中 7 题与 dev 同模板：6/17/76/82/83/89/92），不参与选择 | `test_selection_uses_ids_only`、`evidence/upstream.md` |
| 泄漏检查未覆盖历史助手回复 | 记录实际发送文本 `sent_text`（含助手历史），评分字段在该文本中即被抓到；合法工具名仍放行 | `test_a_grading_field_in_assistant_history_is_caught`、`test_legitimate_tool_names_in_history_do_not_trip_the_leak_check` |
| `smoke --mode live` 永远报错，批量只支持 oracle/silent | 新增 `LiveExecutor`（LiteLLMModel + 上游 UserSimulator + 官方评分），`smoke`/`run` 均支持 `--mode live`；用本地替身端点端到端验证 | `tests/test_live_chain.py` 10 passed |

清单变更导致开发集重跑（同一 run id，先删除旧记录）：`route` K=4/K=6 召回均 0.955（89 步，工具 token 1381/1551，全量 3085）；`context` 238871→212244（0.889x）；`matrix` B/R/C 12/12、V/F 8/12。

V 规则调整：首次重跑 V 退化 6/12，全部因“未先读订单状态”。订单状态检查降为**记录项**而非拒绝（工具本身会拒绝错误状态，评分器也不要求先读）；改后退化降为 4/12，剩余 4 题（81/84/98/106）是预期动作不含身份核验、而 V 要求先核验——保留规则并注明这是重放脚本的产物，需在在线组重测。

`python -m pytest`：199 passed。干净 venv 复验：199 passed、demo PASS、report 12/12、manifests verify ok。

### 2026-12-17 · 生产化加固（负责人授权：一切自行决定，按工业生产标准）

负责人指示“一切都由你来决定，以工业生产 agent 的标准为我们的项目标准”。据此做了六项决定并落地：

| 决定 | 落地 | 证据 |
| --- | --- | --- |
| 清单冻结为公共清单，不再变动 | `manifests/*.json` 与 `FREEZE.json` 一致；`comparison-inputs/` 同步 | `manifests verify` ok |
| 重复调用必须“至多执行一次” | `adapters/at_most_once.py` 包住所有臂的环境：同 ID 第二次返回缓存回执，不触库 | `test_repeated_call_id_executes_once_and_replays_the_receipt` |
| 费用必须可算，上限必须可执行 | `budget.prices` 进配置；`cost` 由 token×单价计算；`spent>=max_total` 或成本未知即停 | `test_the_budget_stops_the_run`、`test_an_unknown_cost_stops_further_spending` |
| 重试只给基础设施故障 | `retry.max_attempts`（按试验）＋`retry.model_retries`（按调用，指数退避）；业务失败与协议失败不重试；关掉 litellm 自带重试 | `test_an_infrastructure_failure_is_retried_and_counted_once` 等 5 个 |
| 失败要分因，不能都算模型错 | 记录与报告新增 `failure_kind`（infrastructure/protocol/business） | `report` 输出 `Missing by cause` |
| 凭据不得出现在任何输出 | 仅从环境变量读取；doctor 只报存在与否 | `tests/test_security.py` 3 passed |

新增 `docs/RUNBOOK.md`：上线前检查、先冒烟再矩阵、停机原因与处置、数据位置、报数前检查、已定决策清单。

验证：`python -m pytest` **210 passed**；五臂 dev 矩阵不变（B/R/C 12/12、V/F 8/12），说明回执缓存与重试不触碰合法轨迹。证据 `evidence/production-hardening.md`。

仍缺：模型 ID、导出的凭据、单价表（`budget.prices`）——配置齐备即可按 RUNBOOK 执行三题冒烟与五组留出实验。

### 2026-12-17 · 生产化加固（负责人授权：一切自行决定，按工业生产标准）

负责人指示“一切都由你来决定，以工业生产 agent 的标准为我们的项目标准”。据此做了六项决定并落地：

| 决定 | 落地 | 证据 |
| --- | --- | --- |
| 清单冻结为公共清单，不再变动 | `manifests/*.json` 与 `FREEZE.json` 一致；`comparison-inputs/` 同步 | `manifests verify` ok |
| 重复调用必须“至多执行一次” | `adapters/at_most_once.py` 包住所有臂的环境：同 ID 第二次返回缓存回执，不触库 | `test_repeated_call_id_executes_once_and_replays_the_receipt` |
| 费用必须可算，上限必须可执行 | `budget.prices` 进配置；`cost` 由 token×单价计算；`spent>=max_total` 或成本未知即停 | `test_the_budget_stops_the_run`、`test_an_unknown_cost_stops_further_spending` |
| 重试只给基础设施故障 | `retry.max_attempts`（按试验）＋`retry.model_retries`（按调用，指数退避）；业务失败与协议失败不重试；关掉 litellm 自带重试 | `test_an_infrastructure_failure_is_retried_and_counted_once` 等 5 个 |
| 失败要分因，不能都算模型错 | 记录与报告新增 `failure_kind`（infrastructure/protocol/business） | `report` 输出 `Missing by cause` |
| 凭据不得出现在任何输出 | 仅从环境变量读取；doctor 只报存在与否 | `tests/test_security.py` 3 passed |

新增 `docs/RUNBOOK.md`：上线前检查、先冒烟再矩阵、停机原因与处置、数据位置、报数前检查、已定决策清单。

验证：`python -m pytest` **210 passed**；五臂 dev 矩阵不变（B/R/C 12/12、V/F 8/12），说明回执缓存与重试不触碰合法轨迹。证据 `evidence/production-hardening.md`。

仍缺：模型 ID、导出的凭据、单价表（`budget.prices`）——配置齐备即可按 RUNBOOK 执行三题冒烟与五组留出实验。

### 2026-12-17 · 在线配置定稿（负责人：模型用 DeepSeek API，其余自行决定）

| 决定 | 值 | 依据 |
| --- | --- | --- |
| Agent 模型 | `deepseek-flash`（DeepSeek-V4.1-Flash-1214），temperature 0.0 | DeepSeek 官方模型列表，tool calls 支持 |
| 用户模拟器模型 | `deepseek-flash` | 同一模型，避免角色差异引入额外变量 |
| 单价 | 输入 0.002、输出 0.008 元／千 token | 官方价目页 2026-12-17：deepseek-flash 高峰、缓存未命中 2／8 元每百万；取高峰为保守上界 |
| 上限 | 50 元 | dev 实测每题约 2 万输入 token → 100 题约 200 万输入＋10 万输出 ≈ 5 元；上限取 10 倍，触顶即停 |
| 凭据 | `DEEPSEEK_API_KEY`，环境变量或项目根 `.env`（导出值优先） | `.env` 已加入 `.gitignore`；密钥从不写入配置或输出 |
| 重试 | 试验 2 次、模型调用 2 次、退避 1 秒 | 只对基础设施故障生效 |

新增：`configs/live.json`（基线臂）、`configs/arms-live/{b,r,c,v,f}.json`（五组在线臂）、CLI 启动时加载 `.env`（不覆盖已导出变量）、`comparison-inputs/configs/live.json` 与 `arms-live/`（供另一份实现对齐条件）。

验证：`DEEPSEEK_API_KEY=占位 .venv/Scripts/python.exe -m agenteval doctor --config configs/live.json` → verdict ok（两个角色 ready=True，cap=50.0）；不设密钥 → 退出 1 并只报密钥缺失，无预算类错误。`pytest` 213 passed（新增 3 个：live 配置除密钥外完整、五组在线臂开关正确、`.env` 可被拾取且不泄露值）。

### 2026-12-17 · 在线配置定稿（负责人：模型用 DeepSeek API，其余自行决定）

| 决定 | 值 | 依据 |
| --- | --- | --- |
| Agent 模型 | `deepseek-flash`（DeepSeek-V4.1-Flash-1214），temperature 0.0 | DeepSeek 官方模型列表，tool calls 支持 |
| 用户模拟器模型 | `deepseek-flash` | 同一模型，避免角色差异引入额外变量 |
| 单价 | 输入 0.002、输出 0.008 元／千 token | 官方价目页 2026-12-17：deepseek-flash 高峰、缓存未命中 2／8 元每百万；取高峰为保守上界 |
| 上限 | 50 元 | dev 实测每题约 2 万输入 token → 100 题约 200 万输入＋10 万输出 ≈ 5 元；上限取 10 倍，触顶即停 |
| 凭据 | `DEEPSEEK_API_KEY`，环境变量或项目根 `.env`（导出值优先） | `.env` 已加入 `.gitignore`；密钥从不写入配置或输出 |
| 重试 | 试验 2 次、模型调用 2 次、退避 1 秒 | 只对基础设施故障生效 |

新增：`configs/live.json`（基线臂）、`configs/arms-live/{b,r,c,v,f}.json`（五组在线臂）、CLI 启动时加载 `.env`（不覆盖已导出变量）、`comparison-inputs/configs/live.json` 与 `arms-live/`（供另一份实现对齐条件）。

验证：`DEEPSEEK_API_KEY=占位 .venv/Scripts/python.exe -m agenteval doctor --config configs/live.json` → verdict ok（两个角色 ready=True，cap=50.0）；不设密钥 → 退出 1 并只报密钥缺失，无预算类错误。`pytest` 213 passed（新增 3 个：live 配置除密钥外完整、五组在线臂开关正确、`.env` 可被拾取且不泄露值）。
