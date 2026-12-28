"""Local-only provider selection. Neither a job nor a message supplies endpoint, model or keys."""
import http.client
import json
import os
import queue
import re
import socket
import threading
import time

KINDS = ("claude-cli", "openai", "anthropic", "ollama", "llamacpp", "kimi", "opencode")
CHAT = {"kimi": "/v1/chat/completions", "opencode": "/inference/openai/v1/chat/completions"}
LOCAL = {"ollama": 11434, "llamacpp": 8080}
CLOUD = {"openai": ("api.openai.com", "OPENAI_API_KEY"),
         "kimi": ("api.moonshot.ai", "MOONSHOT_API_KEY"),
         "opencode": ("opencode.ai", "OPENCODE_API_KEY"),
         "anthropic": ("api.anthropic.com", "ANTHROPIC_API_KEY")}
DEFAULT = {"kind": "claude-cli", "model": "default"}
HARD = ("max_input_tokens", "max_output_tokens", "max_cost_microusd")
MAX_RESPONSE = 2 ** 20


class ProviderError(RuntimeError):
    """Report only the failure category. Never forward provider response bodies."""


class ProviderUnavailable(ProviderError):
    pass


class ProviderTimeout(ProviderError):
    pass


class BudgetExceeded(ProviderError):
    pass


def profile(kind, model, port=None):
    if (kind not in KINDS or not isinstance(model, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,95}", model)
            or re.match(r"(?i)(?:sk-|sl_|ghp_|github_pat_)", model)
            or "://" in model or ".." in model):
        raise ValueError("Invalid provider or model")
    if kind == "ollama" and re.search(r"[-:]cloud(?:$|:)", model, re.I):
        raise ValueError("Only a local Ollama model is allowed")
    result = dict(kind=kind, model=model)
    if kind in LOCAL:
        port = LOCAL[kind] if port is None else port
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Expected a loopback port")
        result["port"] = port
    elif port is not None:
        raise ValueError("Only local providers accept a port")
    return result


def selection(config):
    saved = config.get("provider", DEFAULT)
    if not isinstance(saved, dict) or set(saved) - {"kind", "model", "port"}:
        raise ValueError("Invalid provider configuration")
    return profile(saved.get("kind"), saved.get("model"), saved.get("port"))


def cli_auth(data):
    method = str(data.get("authMethod", "")).lower()
    service = str(data.get("apiProvider", "")).lower()
    if service in ("bedrock", "vertex", "foundry", "vertexai"):
        return "cloud"
    if method in ("api_key", "apikey", "console") or data.get("apiKeySource"):
        return "api_key"
    if method in ("claude.ai", "claudeai") or data.get("subscriptionType"):
        return "subscription"
    return "unknown"


def environment(for_claude=False):
    """Project builds, git, and npm scripts must not inherit model authentication."""
    private = ("OPENAI_", "AZURE_OPENAI_", "CODEX_", "OLLAMA_", "LLAMA_", "LLAMACPP_",
               "MOONSHOT_", "KIMI_", "OPENCODE_")
    if not for_claude:
        private += ("ANTHROPIC_", "CLAUDE_", "CLAUDECODE")
    return {k:v for k,v in os.environ.items() if not k.upper().startswith(private)}


def _request(cfg, path, body, timeout, guard=None):
    # Direct connection only (no proxy, cookies, redirect handling or model-supplied URL).
    kind = cfg["kind"]
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if kind in LOCAL:
        conn = http.client.HTTPConnection("127.0.0.1", cfg["port"], timeout=timeout)
    else:
        host, var = CLOUD[kind]
        secret = os.environ.get(var, "").strip()
        if not secret:
            raise ProviderUnavailable()
        if kind != "anthropic":
            headers["Authorization"] = "Bearer " + secret
        else:
            headers.update({"x-api-key": secret, "anthropic-version": "2023-06-01"})
        conn = http.client.HTTPSConnection(host, timeout=timeout)
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    outcome = queue.Queue(maxsize=1)
    cancel = threading.Event()
    active = []

    def send():
        try:
            conn.connect()
            active.append(conn.sock)
            if cancel.is_set() or time.monotonic() >= until:
                return
            conn.request("GET" if data is None else "POST", path, data, headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ProviderError()
                raw = response.read(MAX_RESPONSE+1)
            if len(raw) > MAX_RESPONSE:
                raise ProviderError()
            value = json.loads(raw)
            if not isinstance(value, dict) or value.get("error"):
                raise ProviderError()
            outcome.put(value)
        except TimeoutError:
            outcome.put(ProviderTimeout())
        except Exception:
            # Even a transport exception can include a credential, model input or raw data.
            outcome.put(ProviderError())
        finally:
            conn.close()

    until = time.monotonic() + timeout
    if guard:
        guard(force=True)
    if time.monotonic() >= until:
        raise ProviderTimeout()
    thread = threading.Thread(target=send, daemon=True)
    thread.start()
    try:
        while True:
            remaining = until - time.monotonic()
            if remaining <= 0:
                raise ProviderTimeout()
            try:
                result = outcome.get(timeout=min(remaining, 1))
            except queue.Empty:
                if guard:
                    guard()
                continue
            if isinstance(result, ProviderError):
                raise result
            return result
    finally:
        cancel.set()
        if active and active[0]:
            try:
                active[0].shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def local_ready(cfg):
    """Check that the configured server already has this model. Never pull or launch one."""
    try:
        ollama = cfg["kind"] == "ollama"
        data = _request(cfg, "/api/tags" if ollama else "/v1/models", None, 2)
        names = {cfg["model"]}
        if ollama and ":" not in cfg["model"]:
            names.add(cfg["model"] + ":latest")
        for model in data["models" if ollama else "data"]:
            name = model.get("name" if ollama else "id")
            if name in names and not (model.get("remote_host") or model.get("remote_model")):
                return True
    except (ProviderError, KeyError, TypeError, AttributeError):
        pass
    return False


def status(cfg, cli_ready=False, cli_method="unknown"):
    kind = cfg["kind"]
    if kind == "claude-cli":
        ready, auth = cli_ready, cli_method
    elif kind in LOCAL:
        ready, auth = local_ready(cfg), "local"
    else:
        ready = bool(os.environ.get(CLOUD[kind][1],"").strip())
        auth = "api_key" if ready else "unknown"
    return dict(kind=kind, model=cfg["model"], auth=auth, ready=bool(ready),
                limits=kind!="claude-cli" and kind not in CHAT)


def limits_for(job, cfg):
    # A lease can pin the expected profile. It can never override local settings.
    if "provider" in job and job["provider"] != {"kind":cfg["kind"],"model":cfg["model"]}:
        raise ProviderUnavailable()
    values = job.get("limits",{})
    if not isinstance(values,dict):
        raise BudgetExceeded()
    result = {k:values.get(k,0) for k in (*HARD,"max_seconds","input_price","output_price")}
    if any(type(n) is not int or n < 0 for n in result.values()):
        raise BudgetExceeded()
    if cfg["kind"] == "claude-cli" and any(result[k] for k in HARD):
        raise BudgetExceeded()
    if cfg["kind"] in CHAT and (result["max_input_tokens"] or result["max_cost_microusd"]):
        raise BudgetExceeded()
    if (cfg["kind"] in CLOUD and result["max_cost_microusd"]
            and not (result["input_price"] and result["output_price"])):
        raise BudgetExceeded()
    return result


def _counter(number):
    if type(number) is not int or not 0 <= number < 10**12:
        raise ProviderError()
    return number


def _price(tokens_in, tokens_out, limits):
    # Team-configured rates in micro-USD per million tokens, rounded upwards per request.
    return (tokens_in*limits["input_price"]+tokens_out*limits["output_price"]+999999)//1000000


def _decode(kind, data):
    if kind=="openai":
        if data.get("status") != "completed":
            raise ProviderError()
        text = "".join(p["text"] for m in data["output"] if m["type"]=="message"
                       for p in m["content"] if p["type"]=="output_text")
    elif kind=="anthropic":
        if data.get("stop_reason") not in ("end_turn","stop_sequence"):
            raise ProviderError()
        text = "".join(p["text"] for p in data["content"] if p["type"]=="text")
    elif kind=="ollama":
        if data.get("done") is not True or data.get("done_reason")=="length":
            raise ProviderError()
        text = data["message"]["content"]
    else:
        choice = data["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise ProviderError()
        text = choice["message"]["content"]
    if not isinstance(text,str) or not text.strip():
        raise ProviderError()
    return text


def _measure(kind, data, usage, limits):
    if kind=="ollama":
        pair = (data.get("prompt_eval_count"),data.get("eval_count"))
    else:
        counters = data.get("usage") or {}
        keys = ("prompt_tokens","completion_tokens") if kind=="llamacpp" or kind in CHAT else ("input_tokens","output_tokens")
        pair = tuple(counters.get(k) for k in keys)
    for k,n in zip(("input_tokens","output_tokens"),pair):
        if n is not None:
            usage[k] = _counter(n)
    if kind in LOCAL:
        usage["cost_microusd"] = 0
    elif None not in pair and limits["input_price"] and limits["output_price"]:
        usage["cost_microusd"] = _price(*pair, limits)
    for k in HARD:
        measured = usage.get(k[4:])
        if limits[k] and (measured is None or measured > limits[k]):
            raise BudgetExceeded()


def generate(cfg, prompt, limits, usage, guard, json_reply=True):
    """Send only a tool-free prompt to the locally selected model."""
    kind = cfg["kind"]
    usage.update(provider=kind,model=cfg["model"])
    deadline = time.monotonic() + min(limits["max_seconds"] or 1800,1800)

    def call(endpoint, body):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderTimeout()
        return _request(cfg,endpoint,body,remaining,guard)

    messages = [dict(role="user",content=prompt)]
    payload = dict(model=cfg["model"])
    if kind=="openai":
        payload.update(input=prompt)
    else:
        payload.update(messages=messages)
    # The cloud token-count endpoints do not generate a completion.
    maximum = min(limits["max_output_tokens"] or 8192,32768)
    cost = limits["max_cost_microusd"]
    if limits["max_input_tokens"] or (cost and kind in CLOUD):
        if kind in CLOUD:
            endpoint = "/v1/responses/input_tokens" if kind=="openai" else "/v1/messages/count_tokens"
            count = _counter(call(endpoint,payload.copy()).get("input_tokens"))
        else:
            # No common local tokenizer. Reserve UTF-8 bytes plus wrapper allowance,
            # then recheck the backend's measured usage before accepting a result.
            count = len(prompt.encode()) + 512
        if limits["max_input_tokens"] and count>limits["max_input_tokens"]:
            raise BudgetExceeded()
        if kind in CLOUD and cost:
            rest = cost*1000000-count*limits["input_price"]
            maximum = min(maximum,rest//limits["output_price"])
            if maximum<1:
                raise BudgetExceeded()
    if kind=="openai":
        endpoint = "/v1/responses"
        payload.update(max_output_tokens=maximum,store=False)
    elif kind=="anthropic":
        endpoint = "/v1/messages"
        payload.update(max_tokens=maximum)
    elif kind=="ollama":
        endpoint = "/api/chat"
        payload.update(stream=False,options={"num_predict":maximum})
        if json_reply:
            payload["format"]="json"
    elif kind in CHAT:
        endpoint = CHAT[kind]
        payload.update(stream=False,max_tokens=maximum)
    elif kind=="llamacpp":
        endpoint = "/v1/chat/completions"
        payload.update(stream=False,max_tokens=maximum)
        if json_reply:
            payload["response_format"]={"type":"json_object"}
    else:
        raise ProviderUnavailable()
    data = call(endpoint,payload)
    try:
        _measure(kind,data,usage,limits)
        return _decode(kind,data)
    except (TypeError, AttributeError, IndexError, KeyError):
        raise ProviderError() from None
