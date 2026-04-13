# llm-ops-agent

> An LLM-powered IoT device operations assistant. Ask questions in natural language — get answers backed by real device data.

Built with **ReAct Agent** (Function Calling), **Streaming SSE**, **cross-conversation persistent memory**, and a clean multi-user web UI.

---

## Features

- **Natural language queries** — "How many devices are online?" / "Which devices have been offline for weeks?"
- **ReAct Agent loop** — LLM autonomously decides which tools to call, chains multi-step queries, returns concise conclusions
- **Streaming output** — first token in < 1s, tool call chain visible in real time
- **Persistent memory** — agent proactively saves discovered facts (device locations, known anomalies) across conversations via `save_memory`; auto-injected into every new session
- **Multi-user shared conversations** — shareable links, polling-based sync for collaborative ops
- **Daily inspection reports** — APScheduler triggers a full platform health report at 09:00 every day (or manually)
- **Full observability** — Langfuse integration for LLM call tracing, token usage, and tool call auditing
- **Demo mode** — runs fully offline with realistic mock data, no real API needed

---

## Architecture

```
Browser
  │  SSE stream (text_chunk / tool_call / done events)
  ▼
FastAPI server
  │
  ├─ ReAct Agent loop
  │     LLM ──── decides tool ────► call_api()
  │     LLM ◄─── tool result ──────     │
  │     LLM ──── final answer           │
  │                                     ▼
  ├─ Tool layer                   Real API  /  Demo data
  │     get_device_summary
  │     list_devices
  │     get_device_status
  │     get_device_report
  │     save_memory / delete_memory
  │
  ├─ SQLite
  │     conversations  (api_history + display turns)
  │     memories       (persistent cross-conversation facts)
  │
  └─ APScheduler  →  daily inspection report at 09:00
```

---

## Quick Start (Demo Mode)

No real API needed.

```bash
git clone https://github.com/your-username/llm-ops-agent
cd llm-ops-agent

pip install -r requirements.txt

cp .env.example .env
# Edit .env: set LLM_API_KEY and LLM_BASE_URL, leave DEMO_MODE=true

uvicorn server:app --reload
# Open http://localhost:8000
```

Try asking:
- 现在有多少设备在线？
- 有哪些设备长期离线，分别属于哪个机构？
- 查一下 DEV-0001 最新的报告

---

## Connect Your Own Platform

1. Set `DEMO_MODE=false` in `.env`
2. Set `DEVICE_API_BASE` and `DEVICE_API_TOKEN`
3. Adapt the endpoint paths in `_real_api()` inside `server.py` to match your platform's API

The tool schema (function names + parameters) is platform-agnostic — only the HTTP calls inside `_real_api()` need to change.

---

## Configuration

| Variable | Description | Default |
|----------|-------------|---------|
| `LLM_BASE_URL` | OpenAI-compatible API base URL | — |
| `LLM_API_KEY` | API key | — |
| `LLM_MODEL` | Model name | `gpt-4o` |
| `DEVICE_API_BASE` | Your IoT platform base URL | — |
| `DEVICE_API_TOKEN` | Bearer token | — |
| `DEMO_MODE` | Use mock data instead of real API | `false` |
| `LANGFUSE_PUBLIC_KEY` | Langfuse observability (optional) | — |
| `LANGFUSE_SECRET_KEY` | Langfuse secret (optional) | — |

---

## Tech Stack

| Layer | Tech |
|-------|------|
| Backend | Python · FastAPI · APScheduler |
| LLM | OpenAI API · Function Calling · Streaming SSE |
| Persistence | SQLite (conversations + memories) |
| Observability | Langfuse |
| Frontend | Vanilla JS · Tailwind CSS · Marked.js |

---

## Key Design Decisions

**Why ReAct over a fixed pipeline?**
The agent decides at runtime which tools to call and in what order. A question like "which offline devices belong to Hospital A?" requires `get_device_summary` → `list_devices` — the agent chains these without hardcoded routing.

**Why persistent memory?**
Ops teams ask the same questions repeatedly. Once the agent discovers "Device DEV-0042 belongs to Ward 3", it saves that fact and never needs to look it up again. Memory is visible and editable in the sidebar.

**Why SSE over WebSocket?**
SSE is unidirectional (server → client), which matches LLM streaming perfectly. Simpler to implement, works through HTTP/2, no connection management overhead.

---

## License

MIT
