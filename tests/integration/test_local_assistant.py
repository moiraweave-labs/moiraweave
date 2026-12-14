"""Contract checks for the optional local Ollama example. No GPU is required."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def agent():
    path = Path(__file__).resolve().parents[2] / "examples/workloads/ollama/agent.py"
    spec = importlib.util.spec_from_file_location("local_assistant", path)
    assert spec and spec.loader
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.ollama = Mock(return_value={"message": {"content": "first reply"}})
    return runtime


def test_history_is_limited_and_scoped_to_the_session(agent):
    assert agent.reply("one", "hello") == "first reply"
    agent.reply("two", "separate")
    assert agent.ollama.call_args.args[1]["messages"] == [
        {"role": "user", "content": "separate"}
    ]
    agent.reply("one", "continue")
    assert [m["content"] for m in agent.ollama.call_args.args[1]["messages"]] == [
        "hello",
        "first reply",
        "continue",
    ]
    for _ in range(10):
        agent.reply("one", "next")
    assert len(agent.HISTORY["one"]) == 12
    for i in range(32):
        agent.reply(str(i), "new")
    assert len(agent.HISTORY) == 32
    assert "one" not in agent.HISTORY


def test_empty_reply_does_not_change_history(agent):
    agent.ollama.return_value = {"message": {"content": " "}}
    with pytest.raises(ValueError):
        agent.reply("test", "example")
    assert "test" not in agent.HISTORY
