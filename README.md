# llm-ops-agent

**中文** | [English](README_EN.md)

> 基于大语言模型的 IoT 设备运营助手。用自然语言提问，Agent 自主调用工具、多步查询，返回简洁结论。

---

## 功能特性

- **自然语言查询** — 「现在有多少设备在线？」「哪些设备长期离线，分别属于哪个机构？」
- **ReAct Agent 主循环** — LLM 自主判断调用哪个工具、按需串联多步查询，最终汇总为自然语言结论
- **流式输出** — 首字响应 < 1s，工具调用链实时可见
- **跨对话持久记忆** — Agent 主动将发现的关键事实（设备归属、异常原因）写入持久存储，下次对话自动注入，无需重复查询
- **多用户共享对话** — 可分享对话链接，支持多人协同查看同一上下文
- **定时巡检日报** — APScheduler 每天 09:00 自动生成全平台健康报告，也可手动触发
- **全链路可观测** — 接入 Langfuse，追踪每次 LLM 调用的 Token 用量、延迟、工具调用记录
- **Demo 模式** — `DEMO_MODE=true` 即可本地运行，无需真实 API，返回模拟数据

---

## 架构

```
浏览器
  │  SSE 流（text_chunk / tool_call / done 事件）
  ▼
FastAPI 服务端
  │
  ├─ ReAct Agent 循环
  │     LLM ──── 决定调用工具 ────► call_api()
  │     LLM ◄─── 工具返回结果 ──────    │
  │     LLM ──── 最终回答               │
  │                                     ▼
  ├─ 工具层                      真实 API / Demo 数据
  │     get_device_summary        设备聚合统计
  │     list_devices              设备列表（分页+过滤）
  │     get_device_status         单设备状态
  │     get_device_report         设备数据报告
  │     save_memory               写入持久记忆
  │     delete_memory             删除持久记忆
  │
  ├─ SQLite
  │     conversations  对话历史（api_history + 展示用 turns）
  │     memories       跨对话持久记忆
  │
  └─ APScheduler  →  每天 09:00 自动生成巡检日报
```

---

## 快速开始（Demo 模式，无需真实 API）

```bash
git clone https://github.com/inobug/llm-ops-agent
cd llm-ops-agent

pip install -r requirements.txt

cp .env.example .env
# 编辑 .env，填入 LLM_API_KEY 和 LLM_BASE_URL
# 保持 DEMO_MODE=true

uvicorn server:app --reload
# 访问 http://localhost:8000
```

试着问：
- 现在有多少设备在线？
- 有哪些设备长期离线？
- 查一下 DEV-0001 最新的报告

---

## 对接真实平台

1. 将 `.env` 中 `DEMO_MODE` 改为 `false`
2. 填写 `DEVICE_API_BASE` 和 `DEVICE_API_TOKEN`
3. 根据你的平台 API，修改 `server.py` 中 `_real_api()` 函数内的接口路径

工具的 schema（函数名和参数定义）与平台无关，只需调整 `_real_api()` 内的 HTTP 请求即可。

---

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `LLM_BASE_URL` | OpenAI 兼容接口地址 | — |
| `LLM_API_KEY` | API Key | — |
| `LLM_MODEL` | 模型名称 | `gpt-4o` |
| `DEVICE_API_BASE` | 设备平台 API 地址 | — |
| `DEVICE_API_TOKEN` | 平台鉴权 Token | — |
| `DEMO_MODE` | 使用模拟数据 | `false` |
| `LANGFUSE_PUBLIC_KEY` | Langfuse 可观测性（可选） | — |
| `LANGFUSE_SECRET_KEY` | Langfuse 密钥（可选） | — |

---

## 技术栈

| 层次 | 技术 |
|------|------|
| 后端 | Python · FastAPI · APScheduler |
| LLM | OpenAI API · Function Calling · Streaming SSE |
| 持久化 | SQLite（对话历史 + 跨对话记忆） |
| 可观测性 | Langfuse |
| 前端 | 原生 JS · Tailwind CSS · Marked.js |

---

## 设计说明

**为什么用 ReAct 而不是固定流程？**
Agent 在运行时自主决定调用哪些工具、以什么顺序调用。「哪些离线设备属于 A 机构？」这类问题需要先查汇总、再过滤列表——Agent 会自动串联，无需硬编码路由逻辑。

**为什么需要持久记忆？**
运营团队会反复问同类问题。Agent 一旦发现「DEV-0042 属于三号病区」，就主动保存，下次直接使用，不再重复查询。记忆内容在侧边栏可见、可删除。

**为什么用 SSE 而不是 WebSocket？**
SSE 单向推送，与 LLM 流式输出天然匹配；实现简单，无需连接状态管理，HTTP/2 原生支持。

---

## License

MIT
