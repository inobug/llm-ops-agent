# llm-ops-agent

[中文](README.md) | **English**

> An LLM-powered IoT device operations assistant. Ask questions in plain English — the Agent autonomously calls tools, chains multi-step queries, and returns concise conclusions.

---

## Features

- **Natural language queries** — "How many devices are online right now?" "Which devices have been offline for a long time, and which organizations do they belong to?"
- **ReAct Agent loop** — The LLM autonomously decides which tools to call, chains them as needed, and summarizes results in natural language
- **Streaming output** — First token in under 1s, tool call chain visible in real time
- **Cross-session persistent memory** — The Agent proactively saves discovered key facts (device ownership, anomaly causes) to persistent storage, which is automatically injected into the next session — no need to re-query
- **Shared conversations** — Share a conversation link so multiple team members can view the same context
- **Scheduled daily inspection report** — APScheduler auto-generates a full platform health report at 09:00 every day; can also be triggered manually
- **Full observability** — Integrated with Langfuse to trace every LLM call: token usage, latency, and tool call records
- **Demo mode** — Set `DEMO_MODE=true` to run locally without any real API — returns simulated data

---

## Architecture

```
Browser
  │  SSE stream (text_chunk / tool_call / done events)
  ▼
FastAPI server
  │
  ├─ ReAct Agent loop
  │     LLM ──── decides to call tool ────► call_api()
  │     LLM ◄─── tool result returned ──────    │
  │     LLM ──── final answer                   │
  │                                             ▼
  ├─ Tool layer                        Real API / Demo data
  │     get_device_summary        Aggregated device statistics
  │     list_devices              Device list (paginated + filtered)
  │     get_device_status         Single device status
  │     get_device_report         Device data report
  │     save_memory               Write to persistent memory
  │     delete_memory             Delete persistent memory
  │
  ├─ SQLite
  │     conversations  Chat history (api_history + display turns)
  │     memories       Cross-session persistent memory
  │
  └─ APScheduler  →  Auto-generates daily inspection report at 09:00
```

---

## Quick Start (Demo Mode — no real API required)

```bash
git clone https://github.com/inobug/llm-ops-agent
cd llm-ops-agent

pip install -r requirements.txt

cp .env.example .env
# Edit .env: fill in LLM_API_KEY and LLM_BASE_URL
# Keep DEMO_MODE=true

uvicorn server:app --reload
# Open http://localhost:8000
```

Try asking:
- How many devices are online right now?
- Which devices have been offline for a long time?
- Show me the latest report for DEV-0001

---

## Connecting to a Real Platform

1. Set `DEMO_MODE=false` in `.env`
2. Fill in `DEVICE_API_BASE` and `DEVICE_API_TOKEN`
3. Update the endpoint paths inside `_real_api()` in `server.py` to match your platform's API

The tool schemas (function names and parameter definitions) are platform-agnostic — you only need to adjust the HTTP requests inside `_real_api()`.

---

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `LLM_BASE_URL` | OpenAI-compatible API endpoint | — |
| `LLM_API_KEY` | API key | — |
| `LLM_MODEL` | Model name | `gpt-4o` |
| `DEVICE_API_BASE` | Device platform API base URL | — |
| `DEVICE_API_TOKEN` | Platform auth token | — |
| `DEMO_MODE` | Use simulated data | `false` |
| `LANGFUSE_PUBLIC_KEY` | Langfuse observability (optional) | — |
| `LANGFUSE_SECRET_KEY` | Langfuse secret key (optional) | — |

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Backend | Python · FastAPI · APScheduler |
| LLM | OpenAI API · Function Calling · Streaming SSE |
| Persistence | SQLite (chat history + cross-session memory) |
| Observability | Langfuse |
| Frontend | Vanilla JS · Tailwind CSS · Marked.js |

---

## Design Notes

**Why ReAct instead of a fixed pipeline?**
The Agent decides at runtime which tools to call and in what order. A question like "Which offline devices belong to Organization A?" requires fetching a summary first, then filtering the list — the Agent chains these steps automatically, with no hardcoded routing logic.

**Why persistent memory?**
Operations teams ask similar questions repeatedly. Once the Agent discovers that "DEV-0042 belongs to Ward 3", it saves that fact proactively. The next session uses it directly without re-querying. Memory entries are visible in the sidebar and can be deleted.

**Why SSE instead of WebSocket?**
SSE is a natural fit for LLM streaming output — it's unidirectional, simple to implement, requires no connection state management, and is natively supported over HTTP/2.

---

## License

MIT
