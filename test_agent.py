"""
Basic tests for llm-ops-agent.
Run with: pytest test_agent.py -v
"""

import os
import tempfile
import pytest

# Use a temp DB file so each test run is isolated
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()

os.environ["DEMO_MODE"]    = "true"
os.environ["LLM_API_KEY"]  = "test"
os.environ["LLM_BASE_URL"] = "http://localhost"
os.environ["DB_PATH"]      = _tmp_db.name

from server import _demo_api, mem_upsert, mem_delete, mem_get_all, build_system_prompt, SYSTEM_PROMPT


# ── Demo API ──────────────────────────────────────────────────

class TestDemoApi:
    def test_summary_shape(self):
        result = _demo_api("get_device_summary", {})
        assert "total" in result
        assert isinstance(result["total"], int)
        assert "tags" in result
        assert result["total"] > 0

    def test_list_devices_default(self):
        result = _demo_api("list_devices", {})
        assert "devices" in result
        assert "total" in result
        assert len(result["devices"]) > 0

    def test_list_devices_only_id(self):
        result = _demo_api("list_devices", {"only_id": True, "pagesize": 5})
        assert isinstance(result["devices"], list)
        assert isinstance(result["devices"][0], str)  # IDs are strings

    def test_list_devices_pagination(self):
        page1 = _demo_api("list_devices", {"page": 1, "pagesize": 10})
        page2 = _demo_api("list_devices", {"page": 2, "pagesize": 10})
        ids1 = {d["id"] for d in page1["devices"]}
        ids2 = {d["id"] for d in page2["devices"]}
        assert ids1.isdisjoint(ids2), "Pages should not overlap"

    def test_device_status_shape(self):
        result = _demo_api("get_device_status", {"device_id": "DEV-0001"})
        assert result["device_id"] == "DEV-0001"
        assert "status" in result
        assert "org" in result

    def test_device_report_shape(self):
        result = _demo_api("get_device_report", {"device_id": "DEV-0042"})
        assert result["device_id"] == "DEV-0042"
        assert "sleep_duration_h" in result
        assert "ahi" in result

    def test_device_report_with_date(self):
        result = _demo_api("get_device_report", {"device_id": "DEV-0001", "date": "2026-01-15"})
        assert result["date"] == "2026-01-15"

    def test_unknown_tool_returns_error(self):
        result = _demo_api("nonexistent_tool", {})
        assert "error" in result


# ── Memory layer ──────────────────────────────────────────────

class TestMemory:
    def setup_method(self):
        """Clear all memories before each test."""
        for key in list(mem_get_all().keys()):
            mem_delete(key)

    def test_upsert_and_get(self):
        mem_upsert("test_key", "test_value")
        mems = mem_get_all()
        assert mems["test_key"] == "test_value"

    def test_upsert_overwrites(self):
        mem_upsert("k", "v1")
        mem_upsert("k", "v2")
        assert mem_get_all()["k"] == "v2"

    def test_delete(self):
        mem_upsert("to_delete", "x")
        mem_delete("to_delete")
        assert "to_delete" not in mem_get_all()

    def test_delete_nonexistent_is_safe(self):
        mem_delete("does_not_exist")  # should not raise

    def test_system_prompt_includes_memories(self):
        mem_upsert("DEV-0001_org", "A区医院")
        prompt = build_system_prompt()
        assert "DEV-0001_org" in prompt
        assert "A区医院" in prompt
        assert SYSTEM_PROMPT in prompt

    def test_system_prompt_without_memories(self):
        prompt = build_system_prompt()
        assert prompt == SYSTEM_PROMPT
