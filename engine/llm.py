import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1017"
TIMEOUT_SECONDS = 180


class LLMError(Exception):
    pass


def load_env():
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def config():
    load_env()
    base_url = os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL
    model = os.environ.get("LLM_MODEL") or DEFAULT_MODEL
    return base_url.rstrip("/"), os.environ.get("LLM_API_KEY", ""), model


def chat(messages, tools=None, json_mode=False, model=None):
    base_url, key, default_model = config()
    if not key:
        raise LLMError(f"LLM_API_KEY is not set; put it in {ENV_FILE}")
    body = {"model": model or default_model, "messages": messages}
    if tools:
        body["tools"] = tools
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as e:
        raise LLMError(f"HTTP {e.code} from {base_url}: {e.read().decode(errors='replace')[:500]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise LLMError(f"no answer from {base_url}: {e}") from None
    if not reply.get("choices"):
        raise LLMError(f"no choices in reply: {str(reply)[:500]}")
    return reply["choices"][0]["message"], reply.get("usage") or {}


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip()).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the reply holds no JSON object")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"the reply is not valid JSON: {e}") from None


QUERY_TOOL = {
    "type": "function",
    "function": {
        "name": "query",
        "description": "Run a read-only Cypher query on the world graph and get the rows back.",
        "parameters": {
            "type": "object",
            "properties": {"cypher": {"type": "string", "description": "One Cypher statement."}},
            "required": ["cypher"],
        },
    },
}
TIMING_PROMPT = [
    {
        "role": "system",
        "content": "You run a game world stored in a graph: (Character)-[:AT]->(Place {id, name}). "
        "Look things up with the query tool before you answer.",
    },
    {"role": "user", "content": "Who is in the place with id 'taproom' right now?"},
]


def time_models(models, calls=5):
    for model in models:
        for _ in range(calls):
            start = time.time()
            try:
                message, usage = chat(TIMING_PROMPT, tools=[QUERY_TOOL], model=model)
            except LLMError as e:
                print(f"{model}  error: {e}")
                break
            tool_calls = message.get("tool_calls") or []
            called = tool_calls[0]["function"]["arguments"] if tool_calls else f"no tool call: {message.get('content')!r:.80}"
            print(f"{model}  {time.time() - start:5.1f} s  {usage.get('completion_tokens', '?'):>5} tokens  {called}")


if __name__ == "__main__":
    time_models(sys.argv[1:] or [config()[2]])
