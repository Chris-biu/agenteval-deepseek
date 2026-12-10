# AgentEval｜DeepSeek 执行记录

当前任务：**M0.2**（离线多轮工具调用）。M0.1 已通过并留证。每次先读同目录的 `AGENTS.md`，结束前更新本页。

| 编号 | 交付点 | 状态 | 验收证据（命令、退出码、相对路径） |
| --- | --- | --- | --- |
| M0.1 | 独立环境与依赖 | 通过 | `pytest -q` 退出 0，30 passed；`python -m agenteval doctor` 退出 0，verdict ok；上游 SHA 核验一致。证据 `evidence/m0.1-environment.md` |
| M0.2 | 离线多轮工具调用 | 进行中 | — |
| M0.3 | 假成功与超时恢复 | 待办 | — |
| M1.1 | 固定上游与清单 | 待办 | — |
| M1.2 | 三条真实冒烟 | 待办 | — |
| M2.1 | 批量、续跑、离线汇总 | 待办 | — |
| M2.2 | 开发集失败归因 | 待办 | — |
| M3.1 | R 路由 | 待办 | — |
| M3.2 | C 上下文 | 待办 | — |
| M3.3 | V 写操作校验 | 待办 | — |
| M4.1 | 冻结与五组正式评测 | 待办 | — |
| M4.2 | 干净复现与对照交付 | 待办 | — |

状态可用“待办／进行中／通过／部分完成／受阻”。修复后追加证据。下次应做什么由依赖与实际记录决定；三项 M3 的先后见 M2.2。手册里的示例命令与预期数据不能填作实测结果。

## 运行条件

| 条目 | 当前值 |
| --- | --- |
| 实现身份 | deepseek |
| 上游目标 SHA | f8de30c298689cbe0117d76a378e7315a17e5bd8（`v0.2.0`） |
| 本地核验 SHA | f8de30c298689cbe0117d76a378e7315a17e5bd8，`git describe` = v0.2.0 |
| Python | 3.13.14，`.venv\Scripts\python.exe`（上游要求 >=3.10） |
| 依赖锁 | `requirements.lock`，121 个固定版本；`pip check` 无冲突 |
| 源码哈希 | 见 `agenteval doctor` 输出（M0.1 记录 `bbaf0ab79e33…`） |
| Agent／用户模拟器／评分角色及模型版本 | 未配置 |
| 已授权在线额度、币种与已用金额 | 未配置；未发生任何付费调用 |
| 公共清单、配置路径与 SHA-256 | 待 M1.1／正式冻结时登记 |
| 运行档位与代码快照 | 待 M4.1 开封前登记 |

## 会话记录

### 2026-12-10 · M0.1 · 通过

做了什么：检出上游 `v0.2.0`，建 `.venv`，装本项目与上游，写配置双档案（offline／live）与 `doctor` 命令，建立 30 条离线测试。

实际命令与退出码：

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `git clone --branch v0.2.0 --single-branch ... vendor/tau2-bench` | 0 | 检出完成 |
| `git -C vendor/tau2-bench rev-parse HEAD` | 0 | `f8de30c298689cbe0117d76a378e7315a17e5bd8` |
| `python -m venv .venv` | 0 | 解释器 `.venv\Scripts\python.exe`（3.13.14） |
| `pip install -e .` / `pip install -e vendor/tau2-bench` | 0 | 两个包均为 editable，路径在本目录内 |
| `pip check` | 0 | No broken requirements found |
| `tau2 check-data` | 0 | Data directory exists |
| `python -m pytest -q` | 0 | 30 passed |
| `python -m agenteval doctor` | 0 | verdict ok，上游 match |
| `python -m agenteval doctor --config configs/live.example.json` | 1 | 三条可读错误，符合“缺字段即拒” |
| `python scripts/bootstrap.py --dry-run` | 0 | 打印安装计划 |

未解决：模型 ID、密钥与额度均未登记，因此 M1.2／M4.1 的在线验收缺条件，按手册先做离线部分。

下一条可执行命令：`python -m agenteval demo --offline`（M0.2 交付后）。

### 会话记录格式

每次追加一条：日期和任务编号、做了什么、实际命令与退出码、预期与实际、证据路径、未解决的问题、下一条可执行命令。遇到范围或实验口径变化，记录原方案、新方案、理由、负责人决定及受影响的运行编号。
