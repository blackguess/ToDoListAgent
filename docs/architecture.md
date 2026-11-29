# 架构设计（草案 v0.2）

本文档记录 ToDoListAgent 的设计。实现过程中如有调整，请同步更新，避免文档与代码脱节。
需求背景见 [requirements.md](requirements.md)。

## 设计原则

1. **会话是任务的一等来源**：任务不是凭空出现的记录，而是从一条或多条会话中抽取出来的，且始终保留回溯链路。
2. **事件驱动更新**：会话新增消息 → 只处理增量 → 生成变更建议 → 应用到任务并留痕。
3. **渠道可插拔**：新增来源只需实现适配器，不改核心流程。
4. **人工优先**：手动改过的字段不被自动更新覆盖；破坏性动作默认确认。
5. **本地优先**：单文件 SQLite，密钥与数据默认不出本机。
6. **可追溯**：任务、状态、执行会话均有事件日志。

## 领域模型

```mermaid
erDiagram
    CHANNEL ||--o{ CONVERSATION : contains
    CONVERSATION ||--o{ MESSAGE : has
    CONVERSATION ||--o{ TASK_SOURCE : referenced_by
    TASK ||--o{ TASK_SOURCE : comes_from
    TASK ||--o{ SESSION : executed_in
    SESSION ||--o{ SESSION_MESSAGE : records
    TASK ||--o{ TASK_EVENT : logs

    CHANNEL { string id string kind }
    CONVERSATION { string id string external_id string title }
    MESSAGE { string id string sender text content datetime sent_at }
    TASK { string id string title string status datetime due_at int revision }
    TASK_SOURCE { string task_id string conversation_id string role }
    SESSION { string id string task_id string status }
    SESSION_MESSAGE { string id string session_id string role text content }
    TASK_EVENT { string id string task_id string type json payload }
```

关键点：

- **任务 ↔ 会话是多对多**（`task_sources`），支持「一件事在多个会话里讨论」。
- **执行会话与来源会话分开**：`conversations` 是信息来源，`sessions` 是 agent 执行记录，避免混淆。
- **消息原样保存**，抽取结果另存为任务字段，便于重新抽取。

## 任务状态机

```mermaid
stateDiagram-v2
    [*] --> inbox
    inbox --> todo
    todo --> doing
    doing --> done
    doing --> todo
    todo --> dropped
    inbox --> dropped
    done --> todo : 重新打开
    dropped --> todo : 重新打开
```

- 状态变更来源：用户手动、会话内容推断、执行会话结束。
- 默认策略：`inbox → todo` 可自动；进入 `done` / `dropped` 需确认（可配置）。
- 每次变更写 `task_events`，记录 actor（`user` / `agent` / `import`）与依据。

## 数据表（初版）

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `channels` | `id`, `kind`, `name`, `config` | 渠道定义，`config` 为 JSON |
| `conversations` | `id`, `channel_id`, `external_id`, `title`, `participants`, `last_synced_at` | 来源会话，`(channel_id, external_id)` 唯一 |
| `messages` | `id`, `conversation_id`, `external_id`, `sender`, `content`, `sent_at`, `raw` | 原始消息，`(conversation_id, external_id)` 唯一 |
| `tasks` | `id`, `title`, `description`, `status`, `priority`, `due_at`, `assignee`, `revision`, `created_by`, `created_at`, `updated_at` | 任务主体；`revision` 每次实质更新 +1 |
| `task_sources` | `task_id`, `conversation_id`, `role`, `evidence_message_id`, `confidence` | 任务与来源会话的关联 |
| `task_field_locks` | `task_id`, `field`, `locked_by`, `locked_at` | 人工锁定字段，自动更新跳过 |
| `sessions` | `id`, `task_id`, `title`, `status`, `started_at`, `ended_at` | 执行会话，一个任务可多个 |
| `session_messages` | `id`, `session_id`, `role`, `content`, `tool_name`, `tool_payload`, `created_at` | 交互记录（含工具调用） |
| `task_events` | `id`, `task_id`, `type`, `actor`, `payload`, `created_at` | 事件日志：创建/字段变更/状态变更/合并/删除/执行 |

索引：`tasks(status, due_at)`、`messages(conversation_id, sent_at)`、`task_events(task_id, created_at)`。

## 采集与更新流程

```text
导入/同步会话
  → 保存新消息（按 external_id 幂等）
  → 对受影响的会话做增量抽取（只喂新消息 + 任务摘要）
  → 匹配已有任务（source_ref / 语义相似）
  → 生成变更建议（新增字段、修改字段、状态流转）
  → 应用策略：人工锁定字段跳过；破坏性变更需确认
  → 写任务新版本 + task_event
```

**更新语义**：

- 只增不改：新消息只补充信息时，追加描述或标签，不覆盖人工内容。
- 字段冲突：以 `task_field_locks` 为准；未锁定字段取更高置信度的推断。
- 删除：会话撤回或用户要求删除时，软删除任务并保留事件，支持恢复。

**为什么只做增量**：会话可能很长，全量重抽成本高且容易产生漂移；增量 + 已有摘要更稳定。

## 执行会话（一键执行）

1. 用户选择任务执行，创建 `session`（状态 `running`）。
2. agent 读取任务、来源会话、历史执行记录作为上下文。
3. 每轮交互写入 `session_messages`，工具调用记录参数与结果摘要。
4. 结束写 `ended_at`，可选地把结论回写任务（描述、状态），并记录 `task_event`。
5. 同一任务可再次执行，产生新会话；历史会话只读保留。

## 模块划分（规划）

```text
src/todolistagent/
├── cli.py              # 命令行入口：task / conversation / run
├── core/
│   ├── models.py       # 领域对象与状态机
│   ├── tasks.py        # 任务 CRUD、字段合并、锁定
│   └── events.py       # 事件日志
├── channels/
│   ├── base.py         # 适配器接口：fetch / normalize
│   ├── generic.py      # 通用文本导入（MVP）
│   └── wechat_localdb.py  # 预留：本地库只读（默认关闭，需显式启用）
├── extraction/
│   ├── rules.py        # 规则抽取（时间、关键词）
│   └── llm.py          # LLM 抽取与合并建议
├── store/
│   ├── db.py           # SQLite 连接与迁移
│   └── schema.sql
└── agent/
    ├── runner.py       # 执行会话循环
    └── tools/          # 工具注册
```

## 安全与隐私

- 密钥只从环境变量/本地 `.env` 读取，`.env` 不入库。
- 调用云端 LLM 前可配置脱敏规则（手机号、身份证、银行卡等）。
- 日志默认脱敏，不记录消息全文；`raw` 字段仅本地保存。
- 数据库文件与导出文件不提交 Git。

## 待定问题

- [x] 微信接入：第一版只做通用文本导入（见 [ADR-0001](decisions/0001-wechat-ingestion.md)）。
- [x] 技术栈：Python 3.12 + SQLite + Typer。
- [ ] LLM 供应商与调用方式（OpenAI 兼容 / 本地模型）。
- [ ] 抽取结果的置信度阈值与确认交互形式。
- [ ] 手机端形态：本地 Web UI + 局域网访问，还是后续做同步服务。
