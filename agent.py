#!/usr/bin/env python3
"""
llm-ops-agent CLI — interactive command-line version
"""

import os
import json
import httpx
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

LLM_BASE  = os.getenv("LLM_BASE_URL")
LLM_KEY   = os.getenv("LLM_API_KEY")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o")

DEVICE_API_BASE    = os.getenv("DEVICE_API_BASE", "")
DEVICE_API_TOKEN   = os.getenv("DEVICE_API_TOKEN", "")
DEVICE_API_HEADERS = {"Authorization": f"Bearer {DEVICE_API_TOKEN}"}

DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"

client = OpenAI(api_key=LLM_KEY, base_url=LLM_BASE)

TOOLS = [
    {"type": "function", "function": {
        "name": "get_device_summary",
        "description": "获取全平台设备聚合统计，返回总设备数和各状态分组数量。",
        "parameters": {"type": "object", "properties": {}}
    }},
    {"type": "function", "function": {
        "name": "list_devices",
        "description": "按条件列出设备列表（分页）。支持按状态、机构过滤。",
        "parameters": {"type": "object", "properties": {
            "filter":   {"type": "string"},
            "page":     {"type": "integer"},
            "pagesize": {"type": "integer"},
            "only_id":  {"type": "boolean"},
        }}
    }},
    {"type": "function", "function": {
        "name": "get_device_status",
        "description": "查询单个设备当前状态。",
        "parameters": {"type": "object",
                       "properties": {"device_id": {"type": "string"}},
                       "required": ["device_id"]}
    }},
    {"type": "function", "function": {
        "name": "get_device_report",
        "description": "查询某设备的数据报告，可指定日期。",
        "parameters": {"type": "object",
                       "properties": {"device_id": {"type": "string"},
                                      "date": {"type": "string"}},
                       "required": ["device_id"]}
    }},
]

def call_api(tool_name: str, tool_input: dict):
    if DEMO_MODE:
        from server import _demo_api
        return _demo_api(tool_name, tool_input)
    try:
        with httpx.Client(base_url=DEVICE_API_BASE, headers=DEVICE_API_HEADERS, timeout=15) as http:
            def get(path, params=None):
                r = http.get(path, params=params)
                result = r.json()
                return result.get("data", result) if isinstance(result, dict) and "data" in result else result
            if tool_name == "get_device_summary":
                data = get("/device/summary")
                if isinstance(data, dict): data.pop("devices", None)
                return data
            elif tool_name == "list_devices":
                return get("/device/", {k: tool_input[k] for k in ("filter","page","pagesize","only_id") if k in tool_input})
            elif tool_name == "get_device_status":
                return get(f"/devicestatus/{tool_input['device_id']}/")
            elif tool_name == "get_device_report":
                did = tool_input["device_id"]
                return get(f"/report_data/{did}/{tool_input['date']}/" if "date" in tool_input else f"/report_data/{did}/")
    except Exception as e:
        return {"error": str(e)}

SYSTEM_PROMPT = "你是一个 IoT 设备运营助手。回答直接给结论，附上关键数字；不确定就用工具查，不要猜。"

def run_agent(user_message: str, history: list) -> str:
    history.append({"role": "user", "content": user_message})
    while True:
        response = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}] + history,
            tools=TOOLS, max_tokens=4096,
        )
        msg = response.choices[0].message
        history.append(msg)
        if response.choices[0].finish_reason == "stop":
            return msg.content or ""
        if response.choices[0].finish_reason == "tool_calls":
            tool_results = []
            for tc in msg.tool_calls:
                tool_input = json.loads(tc.function.arguments)
                print(f"  → {tc.function.name}({json.dumps(tool_input, ensure_ascii=False)})")
                result = call_api(tc.function.name, tool_input)
                tool_results.append({"role": "tool", "tool_call_id": tc.id,
                                     "content": json.dumps(result, ensure_ascii=False, default=str)})
            history.extend(tool_results)

def main():
    mode = "【Demo 模式】" if DEMO_MODE else "【生产模式】"
    print(f"llm-ops-agent 启动 {mode}，输入问题开始对话（exit 退出）\n")
    history = []
    while True:
        try:
            user_input = input("你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见"); break
        if not user_input: continue
        if user_input in ("exit", "quit", "退出"):
            print("再见"); break
        print(f"\nAgent: {run_agent(user_input, history)}\n")

if __name__ == "__main__":
    main()
