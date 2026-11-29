# ToDoListAgent

自动从不同渠道收集、整理任务的个人任务智能体。

> 当前状态：M4 执行会话已可用——`todo run` 一键调用 agent 推进任务，交互过程全程记录，同一任务可多次执行；下一步 M5 渠道与移动端。

## 目标

日常任务散落在微信、邮件、GitHub Issue、日历和随手记录里，容易遗漏，也难以排优先级。ToDoListAgent 希望做到：

- **会话即来源**：从微信等会话中识别待办，生成任务，而不是等人手动录入。
- **随会话更新**：会话有了新进展，相关任务自动跟进（截止时间、优先级、状态），人工改过的字段不被覆盖。
- **多会话关联**：同一件事在多个会话里讨论时，归并为一条任务并保留全部上下文。
- **一键执行**：对任务调用 agent 执行，一个任务可多次执行，每轮交互都有记录。
- **本地优先**：先在电脑本地跑通，数据与密钥留在本机，手机端后续扩展。
- **人工可控**：删除、标记完成等操作默认先确认，自动流转可配置。

## 计划支持的渠道

| 渠道 | 采集方式 | 状态 |
| --- | --- | --- |
| 微信 | 通用文本导入（用户自行整理/导出，MVP 已实现基础版） | 已支持 |
| 邮件（IMAP） | 定时轮询 + 规则/LLM 提取 | 计划中 |
| 即时消息（飞书/企业微信/Slack/Telegram） | 机器人事件或 Webhook | 计划中 |
| GitHub | Issue / PR / Review 请求 | 计划中 |
| 日历 | CalDAV / 各平台 API | 计划中 |
| 随手记（文本/语音） | CLI 或快捷入口 | 计划中 |

具体顺序以路线图为准；每接入一个渠道，都先在 `docs/architecture.md` 中补齐适配器约定。

## 架构概览

```mermaid
flowchart LR
    A[来源会话<br/>微信 / 邮件 / IM] --> B[增量抽取<br/>规则 + LLM]
    B --> C[任务合并<br/>去重 / 字段更新]
    C --> D[(任务库<br/>SQLite)]
    D --> E[状态管理<br/>建议 / 确认 / 流转]
    D --> F[执行会话<br/>一键调用 agent]
    F -.结论回写.-> D
    E -.事件留痕.-> D
```

更多设计细节见 [docs/architecture.md](docs/architecture.md)。

## 仓库结构

```text
.
├── README.md
├── docs/
│   ├── requirements.md          # 需求说明与 MVP 范围
│   ├── architecture.md          # 架构、数据模型与流程
│   └── decisions/               # 架构决策记录（ADR）
├── examples/
│   └── chat-sample.txt          # 可导入的会话文本示例
├── src/todolistagent/
│   ├── cli.py                   # Typer 命令行入口
│   ├── core/                    # 任务、状态机、事件、会话
│   ├── channels/                # 渠道适配器（generic 通用文本导入）
│   └── store/                   # SQLite schema 与连接
├── tests/                       # pytest 测试
├── pyproject.toml
└── .env.example
```

## 路线图

- **M0 仓库与设计**：初始化仓库，需求与架构文档（已完成）。
- **M1 本地核心**：任务模型、SQLite 存储、CLI 增删改查、状态流转、事件日志、通用文本导入（已完成）。
- **M2 会话抽取**：DeepSeek LLM 抽取 + 规则兜底，任务关联来源会话，重复抽取幂等（已完成）。
- **M3 增量更新**：只处理新消息，已有任务按新内容更新，尊重人工锁定并写入事件日志（已完成）。
- **M4 执行会话**：`todo run` 一键调用 agent，多轮交互记录、同一任务多次执行（已完成）。
- **M5 渠道与移动端**：微信自动接入（视合规路线）、邮件等渠道，手机端管理。

## 快速开始

需要 Python 3.12 与 [uv](https://docs.astral.sh/uv/)。在当前受限环境里，uv 缓存需要放在仓库内：

```powershell
$env:UV_CACHE_DIR = ".uv-cache"
uv sync
```

初始化并创建第一条任务：

```powershell
uv run todo init
uv run todo add "准备周会材料" --due "2026-12-01 18:00" -p P1 -t 工作
uv run todo list
```

导入会话文本（格式见 [examples/chat-sample.txt](examples/chat-sample.txt)）：

```powershell
# 导入并立即抽取（默认先预览确认；加 --yes 直接创建）
uv run todo import examples/chat-sample.txt --extract

# 或先导入，再单独抽取
uv run todo import examples/chat-sample.txt
uv run todo extract <会话ID>
```

> 抽取默认使用 DeepSeek；未配置密钥或调用失败时自动回退规则抽取，可用 `--engine llm|rules` 强制指定。

同一会话追加消息后，用相同的 `--external-id` 重新导入，再执行 `extract`：只处理新消息，已有任务按新内容更新；人工编辑过的字段会被锁定，不会被自动覆盖，每次更新都写入事件日志。

调用 agent 执行任务（交互中输入 `:done` 结束，结束时可选写回任务描述或标记完成）：

```powershell
uv run todo run <任务ID>
uv run todo run <任务ID> --once   # 只生成一次执行计划
uv run todo sessions <任务ID>     # 查看该任务的全部执行会话
uv run todo session <会话ID>      # 回看某次交互记录
```

常用命令：

| 命令 | 说明 |
| --- | --- |
| `todo add "标题" [-d 描述] [-p P0-P3] [--due 时间] [-t 标签]` | 创建任务 |
| `todo list [-s 状态] [--all] [--deleted]` | 列出任务 |
| `todo show <ID> [--events]` | 查看详情、来源会话与事件日志 |
| `todo edit <ID> ...` | 编辑任务（人工改动的字段会被锁定） |
| `todo done` / `drop` / `reopen` `<ID>` | 状态流转 |
| `todo delete <ID> [--yes]` | 软删除 |
| `todo import <文件> [--extract] [--engine ...]` | 导入文本会话，可选立即抽取 |
| `todo extract <会话ID> [--engine auto\|llm\|rules] [--yes]` | 从会话抽取任务 |
| `todo run <任务ID> [--once]` | 启动执行会话，调用 agent 推进任务 |
| `todo sessions <任务ID>` / `session <会话ID>` | 查看执行会话与交互记录 |
| `todo conversations` / `conversation <ID>` | 查看来源会话 |

默认数据库为 `data/tasks.db`，可用 `--db` 或环境变量 `TODOLIST_DB_PATH` 覆盖。

运行测试与检查：

```powershell
uv run pytest
uv run ruff check src tests
```

## LLM 配置

默认使用 DeepSeek（OpenAI 兼容接口）。复制 `.env.example` 为 `.env`，填入 `DEEPSEEK_API_KEY`；也支持通用的 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`。没有密钥时自动回退规则抽取，不影响导入与手工任务。

`.env` 已被 `.gitignore` 忽略，不要把真实密钥提交到仓库。

## 隐私与安全

- 所有密钥、Token 只放在本地 `.env`（已被 `.gitignore` 忽略），不提交到仓库。
- 渠道凭据按最小权限申请；首次接入时只读，需要写入的能力单独确认。
- 任务数据默认保存在本地，不上传第三方服务（除非显式启用）。

## 文档

- [需求说明](docs/requirements.md)
- [架构设计](docs/architecture.md)
- [ADR-0001：微信接入先做通用导入](docs/decisions/0001-wechat-ingestion.md)
