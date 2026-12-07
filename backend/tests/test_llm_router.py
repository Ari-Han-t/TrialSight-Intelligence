import pytest

from app.core.config import Settings
from app.core.errors import UpstreamError
from app.llm.router import ChatResult, LLMRouter, ProviderCallError, StreamChunk, parse_chain


class FakeBackend:
    def __init__(self, name, failures=None, text="ok"):
        self.name, self.failures, self.text = name, list(failures or []), text
        self.calls = 0

    def _maybe_fail(self):
        self.calls += 1
        if self.failures:
            err = self.failures.pop(0)
            if err is not None:
                raise err

    def chat(self, model, messages, **kw):
        self._maybe_fail()
        return ChatResult(self.text, [], self.name, model, {"input": 3, "output": 2})

    def stream(self, model, messages, **kw):
        self._maybe_fail()
        for part in ("a", "b"):
            yield StreamChunk(part, provider=self.name, model=model)

    def transcribe(self, model, filename, data, **kw):
        self._maybe_fail()
        return "hello"


def make(backends, now=None):
    clock = now if now is not None else (lambda: 0.0)
    s = Settings(
        llm_reasoning_chain="groq:m1,gemini:m2,openrouter:vendor/m3:free",
        llm_breaker_seconds=60,
        _env_file=None,
    )
    return LLMRouter(s, backends=backends, clock=clock)


def test_parse_chain_keeps_colons_in_model_ids():
    assert parse_chain("openrouter:vendor/m3:free, groq:x") == [("openrouter", "vendor/m3:free"), ("groq", "x")]
    with pytest.raises(ValueError):
        parse_chain("nobody:model")


def test_primary_serves_when_healthy():
    g, m = FakeBackend("groq"), FakeBackend("gemini")
    r = make({"groq": g, "gemini": m})
    res = r.chat("reasoning", [{"role": "user", "content": "hi"}])
    assert (res.provider, g.calls, m.calls) == ("groq", 1, 0)


def test_falls_through_on_429_and_opens_breaker_with_retry_after():
    t = [0.0]
    g = FakeBackend("groq", [ProviderCallError("x", status_code=429, retry_after=30)])
    m = FakeBackend("gemini")
    r = make({"groq": g, "gemini": m}, lambda: t[0])
    assert r.chat("reasoning", []).provider == "gemini"
    assert r.chat("reasoning", []).provider == "gemini"  # groq skipped while cooling down
    assert g.calls == 1
    t[0] = 31.0  # Retry-After (30s) elapsed -> groq is tried again
    assert r.chat("reasoning", []).provider == "groq"
    h = r.health()["providers"]["groq"]
    assert h["rate_limited"] == 1 and h["errors"] == 1 and h["ok"] == 1


def test_default_breaker_when_no_retry_after():
    t = [0.0]
    g = FakeBackend("groq", [ProviderCallError("x", status_code=503)])
    r = make({"groq": g, "gemini": FakeBackend("gemini")}, lambda: t[0])
    r.chat("reasoning", [])
    t[0] = 59.0
    assert r.chat("reasoning", []).provider == "gemini"
    t[0] = 61.0
    assert r.chat("reasoning", []).provider == "groq"


def test_timeouts_and_connection_errors_fall_through():
    g = FakeBackend("groq", [ProviderCallError("t", timeout=True)])
    m = FakeBackend("gemini", [ProviderCallError("c")])
    o = FakeBackend("openrouter")
    r = make({"groq": g, "gemini": m, "openrouter": o})
    assert r.chat("reasoning", []).provider == "openrouter"


def test_bad_request_falls_through_without_breaker():
    g = FakeBackend("groq", [ProviderCallError("bad", status_code=400)])
    r = make({"groq": g, "gemini": FakeBackend("gemini")})
    assert r.chat("reasoning", []).provider == "gemini"
    assert r.chat("reasoning", []).provider == "groq"  # no cooldown for a 400


def test_missing_key_provider_is_skipped():
    r = make({"gemini": FakeBackend("gemini")})  # groq/openrouter have no backend (no key)
    assert r.chat("reasoning", []).provider == "gemini"


def test_all_failing_raises_upstream_error_without_prompt_content():
    g = FakeBackend("groq", [ProviderCallError("x", status_code=500)])
    r = make({"groq": g})
    with pytest.raises(UpstreamError) as e:
        r.chat("reasoning", [{"role": "user", "content": "SECRET PROMPT"}])
    assert "SECRET" not in str(e.value.message)
    assert e.value.code == "llm_unavailable"


def test_no_provider_configured():
    r = make({})
    with pytest.raises(UpstreamError) as e:
        r.chat("reasoning", [])
    assert e.value.code == "llm_unconfigured"


def test_stream_falls_through_before_first_chunk_but_not_after():
    g = FakeBackend("groq", [ProviderCallError("x", status_code=429)])
    r = make({"groq": g, "gemini": FakeBackend("gemini")})
    chunks = list(r.stream("reasoning", []))
    assert chunks[0].provider == "gemini" and "".join(c.text for c in chunks) == "ab"

    class Dies(FakeBackend):
        def stream(self, model, messages, **kw):
            yield StreamChunk("partial", provider="groq", model=model)
            raise ProviderCallError("boom", status_code=500)

    r2 = make({"groq": Dies("groq"), "gemini": FakeBackend("gemini")})
    got = []
    with pytest.raises(UpstreamError) as e:
        for c in r2.stream("reasoning", []):
            got.append(c.text)
    assert got == ["partial"] and e.value.code == "llm_stream_interrupted"


def test_usage_counters_and_health_shape():
    r = make({"groq": FakeBackend("groq")})
    r.chat("reasoning", [])
    h = r.health()
    assert h["providers"]["groq"]["input_tokens"] == 3 and h["providers"]["groq"]["output_tokens"] == 2
    assert h["providers"]["groq"]["configured"] is True and h["providers"]["gemini"]["configured"] is False
    assert [x["provider"] for x in h["roles"]["reasoning"]] == ["groq"]
    assert "free_tier_data_use" in h


def test_auth_failure_disables_provider_for_long_time():
    t = [0.0]
    g = FakeBackend("groq", [ProviderCallError("k", status_code=401)])
    r = make({"groq": g, "gemini": FakeBackend("gemini")}, lambda: t[0])
    r.chat("reasoning", [])
    t[0] = 200.0
    assert r.chat("reasoning", []).provider == "gemini"


def test_speech_transcribe():
    s = Settings(llm_speech_chain="groq:whisper", _env_file=None)
    r = LLMRouter(s, backends={"groq": FakeBackend("groq")})
    assert r.transcribe("a.wav", b"x") == "hello"


def test_stream_records_usage_and_cooldown_seconds():
    class UsageBackend(FakeBackend):
        def stream(self, model, messages, **kw):
            yield StreamChunk("x", provider=self.name, model=model)
            yield StreamChunk(usage={"input": 7, "output": 3}, provider=self.name, model=model)

    clock = [0.0]
    r = make({"groq": UsageBackend("groq")}, now=lambda: clock[0])
    assert "".join(c.text for c in r.stream("reasoning", [])) == "x"
    assert r.stats["groq"].input_tokens == 7 and r.stats["groq"].output_tokens == 3
    r.stats["groq"].breaker_until = 12.0
    assert r.cooldown_seconds("reasoning") == 12.0


def test_rate_limit_blocks_only_the_limited_model_of_a_provider():
    class ModelBackend(FakeBackend):
        def chat(self, model, messages, **kw):
            self.calls += 1
            if model == "m1":
                raise ProviderCallError("HTTP 429", status_code=429, retry_after=30)
            return ChatResult(f"served by {model}", [], self.name, model, {})

    s = Settings(llm_reasoning_chain="groq:m1,groq:m2", _env_file=None)
    clock = [0.0]
    r = LLMRouter(s, backends={"groq": ModelBackend("groq")}, clock=lambda: clock[0])
    assert r.chat("reasoning", []).text == "served by m2"
    assert r.chat("reasoning", []).text == "served by m2"  # m1 is cooling down, m2 keeps serving
    assert r.cooldown_seconds("reasoning") == 0.0
    clock[0] = 31.0
    assert [m for _, m in r._available("reasoning")] == ["m1", "m2"]


def test_default_routing_big_roles_start_on_openrouter_and_small_roles_on_groq():
    s = Settings(_env_file=None, openrouter_reasoning_model="vendor/big:free")
    r = LLMRouter(s, backends={"groq": FakeBackend("groq"), "gemini": FakeBackend("gemini"), "openrouter": FakeBackend("openrouter")})
    reasoning = r.chains["reasoning"]
    assert reasoning[0] == ("openrouter", "vendor/big:free") and reasoning[1] == ("groq", "openai/gpt-oss-120b") and reasoning[2][0] == "gemini"
    assert reasoning[-1] == ("openrouter", "openrouter/free")
    fast = r.chains["fast"]
    assert fast[0] == ("groq", "openai/gpt-oss-20b") and fast[-1] == ("openrouter", "openrouter/free") and [p for p, _ in fast][2] == "gemini"
    assert Settings(_env_file=None, llm_reasoning_chain="groq:x").reasoning_chain == "groq:x"


def test_daily_cap_429_opens_a_long_breaker_and_falls_back_cleanly():
    clock = [0.0]
    ob = FakeBackend("openrouter", failures=[ProviderCallError("HTTP 429", status_code=429, retry_after=3600.0)])
    gq = FakeBackend("groq", text="from groq")
    s = Settings(_env_file=None, openrouter_reasoning_model="vendor/big:free")
    r = LLMRouter(s, backends={"openrouter": ob, "groq": gq}, clock=lambda: clock[0])
    assert r.chat("reasoning", []).text == "from groq"
    assert r.chat("reasoning", []).text == "from groq" and ob.calls == 1  # not tried again while the cap is in effect


def test_gemini_rejecting_foreign_tool_calls_is_parked_so_the_wait_logic_sees_a_cooldown():
    t = [0.0]
    g = FakeBackend("groq", [ProviderCallError("x", status_code=429, retry_after=20)])
    m = FakeBackend("gemini", [ProviderCallError("HTTP 400", status_code=400)])
    o = FakeBackend("openrouter", [ProviderCallError("x", status_code=429, retry_after=30)])
    r = make({"groq": g, "gemini": m, "openrouter": o}, now=lambda: t[0])
    history = [{"role": "user", "content": "q"}, {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
               {"role": "tool", "tool_call_id": "1", "content": "r"}]
    with pytest.raises(UpstreamError):
        r.chat("reasoning", history)
    assert r.cooldown_seconds("reasoning") == 20  # the shortest wait, not 0 because gemini looked usable
    # a plain 400 without tool history is not parked
    m2 = FakeBackend("gemini", [ProviderCallError("HTTP 400", status_code=400)])
    r2 = make({"groq": FakeBackend("groq", [ProviderCallError("x", status_code=429, retry_after=20)]), "gemini": m2,
               "openrouter": FakeBackend("openrouter", [ProviderCallError("x", status_code=429, retry_after=30)])}, now=lambda: t[0])
    with pytest.raises(UpstreamError):
        r2.chat("reasoning", [{"role": "user", "content": "q"}])
    assert r2.cooldown_seconds("reasoning") == 0
