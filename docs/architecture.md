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
| `extracted_messages` | `message_id`, `conversation_id`, `extracted_at` | 已处理消息，保证增量抽取不重复 |
| `task_evidence` | `task_id`, `message_id`, `created_at` | 任务的全部证据消息，便于回溯 |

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

## 执行会话（M4）

1. `todo run <任务>` 创建 `session`（`running`），把任务、来源会话、最近 5 次执行会话的状态作为上下文。
2. 首轮让 agent 给出执行计划和第一步；`--once` 只生成一次计划后结束。
3. 交互模式下逐轮对话，每轮用户与 agent 消息写入 `session_messages`；历史最多带 20 条，避免上下文膨胀。
4. `:done` 结束会话，写 `ended_at`；可选地把最后结论追加到任务描述、把任务标记完成（需确认）。
5. LLM 调用失败时会话标记 `failed`，已写入的消息保留，便于排查。
6. 同一任务可再次执行，产生新会话；历史会话只读保留，可用 `todo sessions` / `todo session` 回看。

## 任务抽取（M2）

1. **选择引擎**：`auto` 优先用 LLM（默认 DeepSeek，OpenAI 兼容）；没有密钥或调用失败时回退规则抽取。`llm` / `rules` 可强制指定。
2. **输入**：会话标题、消息列表（消息 id、时间、发言人、内容）和当前时间。相对时间由模型按当前时间换算。
3. **输出**：JSON 数组，每条包含 `title`、`description`、`due_at`、`priority`、`assignee`、`evidence`、`confidence`。
4. **校验**：`evidence` 必须是本会话真实消息 id；优先级限制在 P0–P3；置信度截断到 0–1；空标题丢弃。
5. **去重**：同一会话已有关联任务时，按「标题归一化相等」或「证据消息重叠」判定为重复，跳过创建。
6. **落库**：`created_by=agent` 创建任务，并在 `task_sources` 记录会话、证据消息与置信度；人工确认后才写入。

## 增量更新（M3）

- **只处理新消息**：`extracted_messages` 记录已抽取的消息；每次抽取只取未处理消息，避免全量重跑和重复建任务。
- **带上下文抽取**：提示词会附带本会话已有任务（id、标题、状态、截止、优先级）；模型输出两类结果：
  - `tasks`：新任务；
  - `updates`：对已有任务的字段更新（`task_id` + `fields` + `evidence`）。
- **更新应用**：`TaskService.update(actor="agent")` 跳过人工锁定字段；`status` 走状态机，非法流转只记警告不中断。
- **变更留痕**：每次真实更新写 `task_updated` 事件（旧值→新值）；证据消息写入 `task_evidence`。
- **预览安全**：只预览未确认时不会标记消息为已处理，下次仍可重试；确认后才写入标记。
- **规则兜底**：规则引擎只新增任务，不推断更新；有已有任务时会明确提示。

## 模块划分

```text
src/todolistagent/
├── cli.py              # 命令行入口
├── llm.py              # DeepSeek / OpenAI 兼容客户端
├── core/
│   ├── models.py       # 领域对象与状态机
│   ├── tasks.py        # 任务 CRUD、字段合并、锁定、来源关联
│   ├── events.py       # 事件日志
│   ├── conversations.py
│   └── sessions.py     # 执行会话与交互记录
├── channels/
│   ├── base.py         # 适配器接口：fetch / normalize
│   └── generic.py      # 通用文本导入（MVP）
├── extraction/
│   ├── models.py       # ExtractedTask / TaskUpdate / ExtractionRun
│   ├── prompt.py       # 提示词构造
│   ├── llm_extractor.py
│   ├── rules.py        # 规则兜底（关键词 + 日期解析）
│   └── service.py      # 引擎选择、校验、去重、落库
├── agent/
│   └── runner.py       # 执行会话循环与结论写回
└── store/
    ├── db.py
    └── schema.sql
```

## 安全与隐私

- 密钥只从环境变量/本地 `.env` 读取，`.env` 不入库。
- 启用云端 LLM 时，会话文本会发送给服务商（默认 DeepSeek）；可改用 `--engine rules` 避免上传。
- 调用云端 LLM 前可配置脱敏规则（手机号、身份证、银行卡等）。
- 日志默认脱敏，不记录消息全文；`raw` 字段仅本地保存。
- 数据库文件与导出文件不提交 Git。

## 待定问题

- [x] 微信接入：第一版只做通用文本导入（见 [ADR-0001](decisions/0001-wechat-ingestion.md)）。
- [x] 技术栈：Python 3.12 + SQLite + Typer。
- [x] LLM：DeepSeek（OpenAI 兼容），无密钥时规则兜底。
- [ ] 抽取结果的置信度阈值（当前全部预览确认，未按分数过滤）。
- [ ] 手机端形态：本地 Web UI + 局域网访问，还是后续做同步服务。
