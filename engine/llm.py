import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
DEFAULT_API = "openai"
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "anthropic/claude-sonnet-5.5"
APIS = ("openai", "anthropic", "claude-cli")
MAX_TOKENS = 16000
TIMEOUT_SECONDS = 60
RETRY_CODES = {408, 429, 500, 502, 503, 504, 529}
CLAUDE_CLI_OPTIONS = {"cli_tools": "", "strict_mcp_config": True, "mcp_config": '{"mcpServers":{}}'}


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
    api = os.environ.get("LLM_API") or DEFAULT_API
    if api not in APIS:
        raise LLMError(f"LLM_API must be one of {', '.join(APIS)}, not {api!r}")
    base_url = (os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    return api, base_url, os.environ.get("LLM_API_KEY", ""), os.environ.get("LLM_MODEL") or DEFAULT_MODEL


def describe():
    api, base_url, _, model = config()
    return f"{model} ({api}, {base_url})"


def post(url, body, headers, timeout):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            error = LLMError(f"HTTP {e.code} from {url}: {e.read().decode(errors='replace')[:500]}")
            if e.code not in RETRY_CODES:
                raise error from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            error = LLMError(f"no answer from {url} within {timeout} s: {e}")
        if attempt == 1:
            print(f"llm: {error}; trying once more", file=sys.stderr, flush=True)
    raise error


def flatten(turns):
    if len(turns) == 1:
        return turns
    earlier = "\n\n".join(f"[{'you' if t['role'] == 'assistant' else 'user'}]\n{t['content']}" for t in turns[:-1])
    return [{"role": "user", "content": f"The conversation so far:\n\n{earlier}\n\n[user, now]\n{turns[-1]['content']}"}]


def filled(message):
    if message["role"] in ("user", "assistant") and not message.get("tool_calls") and not (message.get("content") or "").strip():
        return {**message, "content": "(empty reply)"}
    return message


def chat(messages, tools=None, json_mode=False, model=None, effort=None, timeout=TIMEOUT_SECONDS):
    api, base_url, key, default_model = config()
    if api == "openai":
        if not key:
            raise LLMError(f"LLM_API_KEY is not set; put it in {ENV_FILE}")
        body = {"model": model or default_model, "max_tokens": MAX_TOKENS, "messages": [filled(m) for m in messages]}
        if effort and "claude" in body["model"].lower():
            body["verbosity"] = effort
        elif effort:
            body["reasoning"] = {"effort": effort}
        if tools:
            body["tools"] = tools
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        reply = post(f"{base_url}/chat/completions", body, {"Authorization": f"Bearer {key}"}, timeout)
        if not reply.get("choices"):
            raise LLMError(f"no choices in reply: {str(reply)[:500]}")
        return reply["choices"][0]["message"], reply.get("usage") or {}
    if tools:
        raise LLMError(f"tool calls need LLM_API=openai; with {api}, ask for JSON in the reply text")
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [{"role": m["role"], "content": filled(m)["content"]} for m in messages if m["role"] != "system"]
    body = {"model": model or default_model, "max_tokens": MAX_TOKENS, "system": system, "messages": turns}
    if api == "claude-cli":
        body = {**body, **CLAUDE_CLI_OPTIONS, "messages": flatten(turns)}
        if effort:
            body["effort"] = effort
    elif effort:
        body["output_config"] = {"effort": effort}
    reply = post(f"{base_url}/v1/messages", body, {"x-api-key": key, "anthropic-version": "2023-06-01"} if key else {}, timeout)
    if reply.get("type") == "error" or "content" not in reply:
        raise LLMError(f"error from {base_url}: {str(reply.get('error', reply))[:500]}")
    text = "".join(block.get("text", "") for block in reply["content"] if block.get("type") == "text")
    usage = reply.get("usage") or {}
    return {"role": "assistant", "content": text}, {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens")}


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip()).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the reply holds no JSON object")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"the reply is not valid JSON: {e}") from None


TIMING_PROMPT = [
    {
        "role": "system",
        "content": "You run a game world stored in a graph: (Character)-[:AT]->(Place {id, name}). "
        'To look something up, reply with only {"query": "<one Cypher statement>"}. Otherwise reply with {"answer": "..."}.',
    },
    {"role": "user", "content": "Who is in the place with id 'taproom' right now?"},
]


def time_models(models, calls=5):
    for model in models:
        for _ in range(calls):
            start = time.time()
            try:
                message, usage = chat(TIMING_PROMPT, json_mode=True, model=model)
                reply = parse_json(message.get("content"))
            except (LLMError, ValueError) as e:
                print(f"{model}  error: {e}")
                break
            print(f"{model}  {time.time() - start:5.1f} s  {usage.get('completion_tokens', '?'):>5} tokens  {json.dumps(reply)[:100]}")


if __name__ == "__main__":
    time_models(sys.argv[1:] or [config()[3]])
