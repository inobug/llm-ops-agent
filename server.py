#!/usr/bin/env python3
"""
llm-ops-agent — LLM-powered IoT device operations assistant
Multi-user web server with streaming SSE, persistent memory, and daily reports.
"""

import os
import json
import uuid
import sqlite3
import threading
import time
import re
import httpx
from pathlib import Path
from datetime import datetime
from fastapi import FastAPI, Body
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from pydantic import BaseModel
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler

load_dotenv()

# ── Config ────────────────────────────────────────────────────
LLM_BASE  = os.getenv("LLM_BASE_URL")
LLM_KEY   = os.getenv("LLM_API_KEY")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o")

DEVICE_API_BASE    = os.getenv("DEVICE_API_BASE", "")
DEVICE_API_TOKEN   = os.getenv("DEVICE_API_TOKEN", "")
DEVICE_API_HEADERS = {"Authorization": f"Bearer {DEVICE_API_TOKEN}"}

DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"
DB_PATH   = os.getenv("DB_PATH", "conversations.db")

# ── LLM client (Langfuse drop-in if configured) ───────────────
try:
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        from langfuse.openai import OpenAI
    else:
        from openai import OpenAI
except ImportError:
    from openai import OpenAI

client = OpenAI(api_key=LLM_KEY, base_url=LLM_BASE)
app    = FastAPI()

# ── SQLite ────────────────────────────────────────────────────
def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id          TEXT PRIMARY KEY,
                created_by  TEXT,
                title       TEXT DEFAULT '新对话',
                api_history TEXT DEFAULT '[]',
                turns       TEXT DEFAULT '[]',
                updated_at  TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                key        TEXT PRIMARY KEY,
                value      TEXT,
                updated_at TEXT
            )
        """)
        try:
            conn.execute("ALTER TABLE conversations ADD COLUMN title TEXT DEFAULT '新对话'")
        except Exception:
            pass
        conn.commit()

init_db()

# ── Memory helpers ────────────────────────────────────────────
def mem_get_all() -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT key, value FROM memories ORDER BY updated_at DESC").fetchall()
        return {r[0]: r[1] for r in rows}

def mem_upsert(key: str, value: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO memories(key,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, datetime.now().isoformat())
        )
        conn.commit()

def mem_delete(key: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM memories WHERE key=?", (key,))
        conn.commit()

def build_system_prompt() -> str:
    mems = mem_get_all()
    prompt = SYSTEM_PROMPT
    if mems:
        lines = "\n".join(f"- {k}：{v}" for k, v in mems.items())
        prompt += f"\n\n【已知信息（历史对话积累，可直接使用）】\n{lines}"
    return prompt


_last_mem_manage = 0.0

def mem_auto_manage():
    """Auto-compact memories in background: merge duplicates, compress long entries, drop stale ones."""
    global _last_mem_manage
    now = time.time()
    if now - _last_mem_manage < 600:   # debounce: at most once per 10 min
        return
    _last_mem_manage = now

    mems = mem_get_all()
    if len(mems) < 5:
        return

    mem_text = "\n".join(f"- {k}: {v}" for k, v in mems.items())
    prompt = f"""The following are persistent memory entries stored by an IoT operations assistant:

{mem_text}

Analyze these entries and return a JSON list of operations (only entries that need changing):
{{"ops": [
  {{"op": "delete", "key": "key_to_delete"}},
  {{"op": "upsert", "key": "new_key", "value": "merged or compressed content"}}
]}}

Rules:
1. Merge highly duplicate entries (e.g. multiple records for the same device or org)
2. Compress any value longer than 100 characters into a concise summary
3. Delete clearly temporary records (containing phrases like "investigating", "pending", "TBD")
4. Leave uncertain entries unchanged

Return {{"ops": []}} if no changes are needed.
Return JSON only, no other text."""

    try:
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1024,
        )
        raw = resp.choices[0].message.content or ""
        m = re.search(r'\{.*\}', raw, re.DOTALL)
        if not m:
            return
        result = json.loads(m.group())
        ops = result.get("ops", [])
        for op in ops:
            if op.get("op") == "delete" and op.get("key"):
                mem_delete(op["key"])
            elif op.get("op") == "upsert" and op.get("key") and op.get("value"):
                mem_upsert(op["key"], op["value"])
        if ops:
            print(f"[memory-gc] applied {len(ops)} ops")
    except Exception as e:
        print(f"[memory-gc] failed: {e}")

# ── DB helpers ────────────────────────────────────────────────
def db_get(conv_id: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
        if not row:
            return None
        return {
            "id":          row["id"],
            "created_by":  row["created_by"],
            "title":       row["title"] or "新对话",
            "api_history": json.loads(row["api_history"]),
            "turns":       json.loads(row["turns"]),
            "updated_at":  row["updated_at"],
        }

def db_save(conv_id: str, api_history: list, turns: list):
    params = [
        json.dumps(api_history, ensure_ascii=False, default=str),
        json.dumps(turns,       ensure_ascii=False, default=str),
        datetime.now().isoformat(),
    ]
    title_sql = ""
    if len(turns) == 1:
        q = turns[0].get("question", "新对话")
        title_sql = ", title=?"
        params.append(q[:25] + ("…" if len(q) > 25 else ""))
    params.append(conv_id)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            f"UPDATE conversations SET api_history=?, turns=?, updated_at=?{title_sql} WHERE id=?",
            params
        )
        conn.commit()

# ── Tools ─────────────────────────────────────────────────────
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_device_summary",
            "description": (
                "获取全平台设备聚合统计，返回总设备数和各状态分组数量。"
                "适合回答「共有多少设备」「在线多少」等统计类问题，优先使用此工具。"
            ),
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_devices",
            "description": "按条件列出设备列表（分页）。支持按状态、机构、标签过滤。",
            "parameters": {
                "type": "object",
                "properties": {
                    "filter":   {"type": "string",  "description": "过滤条件，如「在线」「离线」或机构名称"},
                    "page":     {"type": "integer", "description": "页码，默认1"},
                    "pagesize": {"type": "integer", "description": "每页数量，默认20，最大100"},
                    "only_id":  {"type": "boolean", "description": "只返回设备ID列表"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_device_status",
            "description": "查询单个设备当前状态：在线/离线、最后上传时间、工作状态等。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_id": {"type": "string", "description": "设备 ID"}
                },
                "required": ["device_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_device_report",
            "description": "查询某设备的数据报告，可指定日期，不填返回最新报告。",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_id": {"type": "string", "description": "设备 ID"},
                    "date":      {"type": "string", "description": "日期 YYYY-MM-DD"}
                },
                "required": ["device_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": (
                "把重要发现保存为持久记忆，下次对话自动注入，无需重复查询。"
                "适合保存：设备归属机构、反复出现的异常原因、已知的平台规律。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "key":   {"type": "string", "description": "记忆标识（唯一，相同 key 会覆盖）"},
                    "value": {"type": "string", "description": "要记住的内容"}
                },
                "required": ["key", "value"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_memory",
            "description": "删除一条持久记忆（信息已过时或确认错误时使用）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "要删除的记忆 key"}
                },
                "required": ["key"]
            }
        }
    },
]

# ── Demo data (DEMO_MODE=true) ────────────────────────────────
def _demo_api(tool_name: str, tool_input: dict):
    """Returns realistic mock data. Used when DEMO_MODE=true."""
    if tool_name == "get_device_summary":
        return {
            "total": 156,
            "tags": {
                "在线": 89, "今日在线": 102, "近期在线": 134,
                "今日不在线": 54, "长期离线": 22, "在床": 67,
                "A区医院": 45, "B区诊所": 38, "C区养老院": 73,
            }
        }
    if tool_name == "list_devices":
        orgs  = ["A区医院", "B区诊所", "C区养老院"]
        statuses = ["在线", "在线", "离线"]
        page     = tool_input.get("page", 1)
        pagesize = min(tool_input.get("pagesize", 20), 100)
        devices  = [
            {
                "id": f"DEV-{i:04d}",
                "status": statuses[i % 3],
                "org": orgs[i % 3],
                "last_seen": f"2026-04-10T{6 + i % 12:02d}:30:00",
                "in_bed": i % 4 != 0,
            }
            for i in range((page - 1) * pagesize + 1, page * pagesize + 1)
            if i <= 156
        ]
        if tool_input.get("only_id"):
            devices = [d["id"] for d in devices]
        return {"total": 156, "page": page, "devices": devices}
    if tool_name == "get_device_status":
        did = tool_input.get("device_id", "DEV-0001")
        return {
            "device_id": did,
            "status": "在线",
            "in_bed": True,
            "last_report": "2026-04-10T06:45:00",
            "signal_strength": -65,
            "org": "A区医院",
        }
    if tool_name == "get_device_report":
        did  = tool_input.get("device_id", "DEV-0001")
        date = tool_input.get("date", "2026-04-10")
        return {
            "device_id": did,
            "date": date,
            "sleep_duration_h": 7.2,
            "sleep_efficiency_pct": 86.4,
            "ahi": 3.8,
            "deep_sleep_pct": 22.1,
            "rem_pct": 18.7,
            "hr_avg_bpm": 63,
            "rr_avg_bpm": 15.1,
            "in_bed_duration_h": 8.3,
        }
    return {"error": f"unknown tool in demo mode: {tool_name}"}

# ── Real device API ───────────────────────────────────────────
def _real_api(tool_name: str, tool_input: dict, _retry: bool = False):
    """
    Calls your real IoT platform API.
    Adapt the endpoint paths below to match your platform.
    Auto-retries once on timeout or 5xx errors.
    """
    try:
        with httpx.Client(base_url=DEVICE_API_BASE, headers=DEVICE_API_HEADERS, timeout=15) as http:
            def get(path, params=None):
                r = http.get(path, params=params)
                result = r.json()
                return result.get("data", result) if isinstance(result, dict) and "data" in result else result

            if tool_name == "get_device_summary":
                data = get("/device/summary")
                if isinstance(data, dict):
                    data.pop("devices", None)   # strip large device list if present
                return data

            elif tool_name == "list_devices":
                params = {k: tool_input[k] for k in ("filter", "page", "pagesize", "only_id") if k in tool_input}
                return get("/device/", params)

            elif tool_name == "get_device_status":
                return get(f"/devicestatus/{tool_input['device_id']}/")

            elif tool_name == "get_device_report":
                did = tool_input["device_id"]
                if "date" in tool_input:
                    return get(f"/report_data/{did}/{tool_input['date']}/")
                return get(f"/report_data/{did}/")

            return {"error": f"unknown tool: {tool_name}"}

    except httpx.TimeoutException:
        if not _retry:
            time.sleep(1)
            result = _real_api(tool_name, tool_input, _retry=True)
            result["retried"] = True
            return result
        return {"error": "API timeout, retry failed", "error_type": "timeout", "retried": True}

    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        if code >= 500 and not _retry:
            time.sleep(1)
            result = _real_api(tool_name, tool_input, _retry=True)
            result["retried"] = True
            return result
        return {
            "error": str(e),
            "error_type": "server_error" if code >= 500 else "auth_error",
            "retried": _retry,
        }

    except Exception as e:
        return {"error": str(e), "error_type": "unknown"}

# ── Unified tool dispatcher ───────────────────────────────────
def call_api(tool_name: str, tool_input: dict):
    if tool_name == "save_memory":
        mem_upsert(tool_input["key"], tool_input["value"])
        return {"ok": True, "key": tool_input["key"]}
    if tool_name == "delete_memory":
        mem_delete(tool_input["key"])
        return {"ok": True}
    return _demo_api(tool_name, tool_input) if DEMO_MODE else _real_api(tool_name, tool_input)

# ── System prompt ─────────────────────────────────────────────
SYSTEM_PROMPT = """你是一个 IoT 设备运营助手。你可以查询设备状态、统计报告、机构数据，帮助运营团队快速了解平台情况。

做事原则：
- 回答直接给结论，附上关键数字，不要只复述原始 JSON
- 统计类问题优先用 get_device_summary，一次拿到所有聚合数据
- 发现异常主动追查：设备离线 → 查最后上报时间 → 查所属机构
- 不确定就用工具查，不要猜
- 发现值得记住的信息（设备归属、异常原因、规律）主动调用 save_memory 保存"""

# ── Non-streaming agent (for scheduled tasks) ─────────────────
def run_agent_sync(question: str, author: str = "系统巡检"):
    messages = [{"role": "user", "content": question}]
    current_turn = {"author": author, "question": question,
                    "thinking": "", "tool_calls": [], "answer": ""}
    while True:
        response = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "system", "content": build_system_prompt()}] + messages,
            tools=TOOLS, max_tokens=4096,
        )
        msg     = response.choices[0].message
        content = msg.content or ""
        if msg.tool_calls:
            if content:
                current_turn["thinking"] += content
            messages.append({
                "role": "assistant", "content": content or None,
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ]
            })
            for tc in msg.tool_calls:
                try:
                    tool_input = json.loads(tc.function.arguments)
                except Exception:
                    tool_input = {}
                current_turn["tool_calls"].append({"name": tc.function.name, "args": tool_input})
                result = call_api(tc.function.name, tool_input)
                messages.append({
                    "role": "tool", "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str)
                })
        else:
            current_turn["answer"] = content
            messages.append({"role": "assistant", "content": content})
            threading.Thread(target=mem_auto_manage, daemon=True).start()
            return messages, current_turn

# ── Daily report ──────────────────────────────────────────────
REPORT_PROMPT = """\
请生成今日平台巡检报告，包括：
1. 总设备数和在线率
2. 今日在线 / 今日不在线 / 长期离线各有多少
3. 长期离线设备列表（列出设备 ID 和所属机构，最多 20 台）
4. 整体评估与建议
用 Markdown 格式输出，结构清晰。"""

def run_daily_report():
    date_str = datetime.now().strftime("%Y-%m-%d")
    conv_id  = uuid.uuid4().hex[:8]
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO conversations (id, created_by, title, api_history, turns, updated_at) "
            "VALUES (?,?,?,'[]','[]',?)",
            (conv_id, "系统巡检", f"巡检报告 {date_str}", datetime.now().isoformat())
        )
        conn.commit()
    try:
        messages, turn = run_agent_sync(REPORT_PROMPT)
        db_save(conv_id, messages, [turn])
        print(f"[巡检] {date_str} 报告完成 conv_id={conv_id}")
    except Exception as e:
        print(f"[巡检] 失败: {e}")

# ── HTTP routes ───────────────────────────────────────────────
HTML = Path("index.html").read_text(encoding="utf-8")

@app.get("/")
@app.get("/chat/{conv_id}")
def index(conv_id: str = ""):
    return HTMLResponse(HTML)

@app.delete("/api/conversations/{conv_id}")
def delete_conv(conv_id: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM conversations WHERE id=?", (conv_id,))
        conn.commit()
    return {"ok": True}

@app.post("/api/conversations")
def create_conv(body: dict = Body(default={})):
    conv_id = uuid.uuid4().hex[:8]
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO conversations (id, created_by, api_history, turns, updated_at) VALUES (?,?,'[]','[]',?)",
            (conv_id, body.get("created_by", "匿名"), datetime.now().isoformat())
        )
        conn.commit()
    return {"id": conv_id}

@app.get("/api/conversations")
def list_convs():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, created_by, title, updated_at FROM conversations ORDER BY updated_at DESC LIMIT 50"
        ).fetchall()
        return [{"id": r["id"], "created_by": r["created_by"],
                 "title": r["title"] or "新对话", "updated_at": r["updated_at"]}
                for r in rows]

@app.get("/api/conversations/{conv_id}")
def get_conv(conv_id: str):
    conv = db_get(conv_id)
    if not conv:
        return JSONResponse(status_code=404, content={"error": "Not found"})
    return {"id": conv["id"], "created_by": conv["created_by"],
            "title": conv["title"], "turns": conv["turns"]}

@app.get("/api/conversations/{conv_id}/updates")
def poll_updates(conv_id: str, since: int = 0):
    conv = db_get(conv_id)
    if not conv:
        return JSONResponse(status_code=404, content={"error": "Not found"})
    turns = conv["turns"]
    return {"total": len(turns), "new_turns": turns[since:]}

@app.get("/api/memories")
def list_memories():
    return [{"key": k, "value": v} for k, v in mem_get_all().items()]

@app.delete("/api/memories/{key:path}")
def remove_memory(key: str):
    mem_delete(key)
    return {"ok": True}

@app.post("/api/report/trigger")
def trigger_report():
    threading.Thread(target=run_daily_report, daemon=True).start()
    return {"status": "started"}

class ConvChatRequest(BaseModel):
    author: str
    question: str

@app.post("/api/conversations/{conv_id}/chat")
def conv_chat(conv_id: str, req: ConvChatRequest):
    conv = db_get(conv_id)
    if not conv:
        return JSONResponse(status_code=404, content={"error": "Not found"})

    def generate():
        messages = list(conv["api_history"]) + [{"role": "user", "content": req.question}]
        turns    = list(conv["turns"])
        current_turn = {"author": req.author, "question": req.question,
                        "thinking": "", "tool_calls": [], "answer": ""}
        while True:
            stream = client.chat.completions.create(
                model=LLM_MODEL,
                messages=[{"role": "system", "content": build_system_prompt()}] + messages,
                tools=TOOLS, max_tokens=4096, stream=True,
            )
            content        = ""
            tool_calls_acc = {}
            for chunk in stream:
                delta = chunk.choices[0].delta
                if delta.content:
                    content += delta.content
                    yield "data: {}\n\n".format(
                        json.dumps({"type": "text_chunk", "content": delta.content}, ensure_ascii=False)
                    )
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_acc:
                            tool_calls_acc[idx] = {"id": "", "name": "", "arguments": ""}
                        if tc.id:                  tool_calls_acc[idx]["id"]        = tc.id
                        if tc.function.name:       tool_calls_acc[idx]["name"]     += tc.function.name
                        if tc.function.arguments:  tool_calls_acc[idx]["arguments"]+= tc.function.arguments

            if tool_calls_acc:
                if content:
                    current_turn["thinking"] += content
                messages.append({
                    "role": "assistant", "content": content or None,
                    "tool_calls": [
                        {"id": tc["id"], "type": "function",
                         "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                        for tc in tool_calls_acc.values()
                    ]
                })
                for idx in sorted(tool_calls_acc):
                    tc = tool_calls_acc[idx]
                    try:
                        tool_input = json.loads(tc["arguments"])
                    except Exception:
                        tool_input = {}
                    current_turn["tool_calls"].append({"name": tc["name"], "args": tool_input})
                    yield "data: {}\n\n".format(
                        json.dumps({"type": "tool_call", "name": tc["name"], "args": tool_input}, ensure_ascii=False)
                    )
                    result = call_api(tc["name"], tool_input)
                    messages.append({
                        "role": "tool", "tool_call_id": tc["id"],
                        "content": json.dumps(result, ensure_ascii=False, default=str)
                    })
                    yield "data: {}\n\n".format(
                        json.dumps({
                            "type": "tool_result",
                            "name": tc["name"],
                            "ok": "error" not in result,
                            "retried": result.get("retried", False),
                        }, ensure_ascii=False)
                    )
            else:
                current_turn["answer"] = content
                turns.append(current_turn)
                db_save(conv_id, messages, turns)
                yield "data: {}\n\n".format(
                    json.dumps({"type": "done", "turn": current_turn}, ensure_ascii=False, default=str)
                )
                threading.Thread(target=mem_auto_manage, daemon=True).start()
                break

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

# ── Scheduler: daily report at 09:00 ──────────────────────────
_scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
_scheduler.add_job(run_daily_report, "cron", hour=9, minute=0)
_scheduler.start()
