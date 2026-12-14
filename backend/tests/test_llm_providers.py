"""
Unit tests for the AI provider dispatch: Kiste model names stay on Kiste, "anthropic/..." and "openai/..." go to
the cloud SDKs with the right parameters, and failures become errors the UI can show.
The SDK packages are replaced by fakes, so no network and no API keys are needed.
"""

import json
import sys
import types
import unittest
from unittest.mock import patch

from services import llm_providers
from services.llm_providers import (
    split_model, json_text, cloud_providers, call_anthropic, call_openai, call_anthropic_meta, call_openai_meta,
    LLMProviderError, KisteConnectionError,
)
from services.local_llm_service import LocalLLMService, kiste_shape_generation_options


MESSAGES = [
    {"role": "system", "content": "You are a SHACL generator."},
    {"role": "user", "content": "Write a shape."},
]


def fake_sdk(name: str, create):
    """A stand-in for the anthropic / openai package: exception classes plus a client whose create() is `create`."""
    module = types.ModuleType(name)
    for exc in ("AuthenticationError", "RateLimitError", "APIStatusError", "APIConnectionError"):
        setattr(module, exc, type(exc, (Exception,), {}))
    calls = []

    def recording_create(**kwargs):
        calls.append(kwargs)
        return create(**kwargs)

    if name == "anthropic":
        client = types.SimpleNamespace(messages=types.SimpleNamespace(create=recording_create))
        module.Anthropic = lambda **kw: client
    else:
        client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=recording_create)))
        module.OpenAI = lambda **kw: client
    module.calls = calls
    return module


def claude_reply(text, stop_reason="end_turn", model="claude-opus-5-5-20260301"):
    block = types.SimpleNamespace(type="text", text=text)
    return lambda **kw: types.SimpleNamespace(content=[block], stop_reason=stop_reason, stop_details=None, model=model)


def openai_reply(text, model="gpt-5.5-2026-04-01"):
    msg = types.SimpleNamespace(content=text)
    return lambda **kw: types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)], model=model)


class TestModelRouting(unittest.TestCase):

    def test_split_model(self):
        self.assertEqual(split_model("Qwen3.6-35B-A3B-MLX-8bit"), ("kiste", "Qwen3.6-35B-A3B-MLX-8bit"))
        self.assertEqual(split_model("anthropic/claude-opus-5-5"), ("anthropic", "claude-opus-5-5"))
        self.assertEqual(split_model("openai/gpt-5.5"), ("openai", "gpt-5.5"))
        self.assertEqual(split_model(None), ("kiste", None))

    def test_json_text_strips_fences_and_chatter(self):
        self.assertEqual(json_text('```json\n{"a": 1}\n```'), '{"a": 1}')
        self.assertEqual(json_text('Here is the result:\n{"a": 1}\nHope this helps.'), '{"a": 1}')
        self.assertEqual(json_text('[1, 2]'), '[1, 2]')
        self.assertEqual(json_text('no json here'), 'no json here')

    def test_cloud_providers_listed_only_with_key(self):
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": ""}):
            self.assertEqual(cloud_providers(), [])
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": ""}):
            providers = cloud_providers()
            self.assertEqual([p["id"] for p in providers], ["anthropic"])
            self.assertIn("anthropic/claude-opus-5-5", [m["id"] for m in providers[0]["models"]])
        with patch.dict("os.environ", {"OPENAI_API_KEY": "k", "OPENAI_MODELS": "gpt-5.5, gpt-9-test"}):
            openai = next(p for p in cloud_providers() if p["id"] == "openai")
            self.assertEqual([m["id"] for m in openai["models"]], ["openai/gpt-5.5", "openai/gpt-9-test"])
            self.assertEqual(openai["models"][0]["label"], "GPT-5.5")  # known model keeps its metadata

    def test_dispatcher_routes_by_prefix(self):
        service = LocalLLMService()
        with patch.object(llm_providers, "call_anthropic", return_value='```json\n{"ok": 1}\n```') as claude, \
             patch("services.local_llm_service.call_anthropic", claude), \
             patch("services.local_llm_service.call_openai", return_value="openai text") as gpt, \
             patch.object(LocalLLMService, "_call_kiste_server", return_value="kiste text") as kiste:
            self.assertEqual(service._call_kiste(MESSAGES, json_mode=True, model_override="anthropic/claude-opus-5-5"), '{"ok": 1}')
            self.assertEqual(service._call_kiste(MESSAGES, model_override="openai/gpt-5.5"), "openai text")
            self.assertEqual(service._call_kiste(MESSAGES, model_override="Qwen3.6-35B-A3B-MLX-8bit"), "kiste text")
            self.assertEqual(service._call_kiste(MESSAGES), "kiste text")
            self.assertEqual(claude.call_args.args[0], "claude-opus-5-5")
            self.assertEqual(gpt.call_args.args[0], "gpt-5.5")
            self.assertEqual([c.args[3] for c in kiste.call_args_list], ["Qwen3.6-35B-A3B-MLX-8bit", None])
        with self.assertRaises(KisteConnectionError):
            service._call_kiste(MESSAGES, model_override="gemini/pro")


class TestAnthropic(unittest.TestCase):

    def test_request_shape(self):
        sdk = fake_sdk("anthropic", claude_reply("inst:Shape a sh:NodeShape ."))
        with patch.dict(sys.modules, {"anthropic": sdk}), patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            text = call_anthropic("claude-opus-5-5", MESSAGES, json_mode=True, reasoning_effort="low")
        self.assertEqual(text, "inst:Shape a sh:NodeShape .")
        call = sdk.calls[0]
        self.assertEqual(call["model"], "claude-opus-5-5")
        self.assertEqual(call["messages"], [{"role": "user", "content": "Write a shape."}])
        self.assertTrue(call["system"].startswith("You are a SHACL generator."))
        self.assertIn("single JSON object", call["system"])  # JSON mode is a system instruction for Claude
        self.assertEqual(call["output_config"], {"effort": "low"})
        self.assertNotIn("temperature", call)
        self.assertNotIn("thinking", call)  # adaptive thinking is the model default

    def test_missing_key_and_refusal(self):
        sdk = fake_sdk("anthropic", claude_reply("", stop_reason="refusal"))
        with patch.dict(sys.modules, {"anthropic": sdk}):
            with patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}):
                with self.assertRaises(LLMProviderError) as ctx:
                    call_anthropic("claude-opus-5-5", MESSAGES)
                self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))
            with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
                with self.assertRaises(LLMProviderError) as ctx:
                    call_anthropic("claude-opus-5-5", MESSAGES)
                self.assertIn("declined", str(ctx.exception))

    def test_sdk_errors_become_provider_errors(self):
        sdk = fake_sdk("anthropic", claude_reply("x"))

        def raise_auth(**kw):
            raise sdk.AuthenticationError("bad key")
        sdk.Anthropic = lambda **kw: types.SimpleNamespace(messages=types.SimpleNamespace(create=raise_auth))
        with patch.dict(sys.modules, {"anthropic": sdk}), patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            with self.assertRaises(LLMProviderError) as ctx:
                call_anthropic("claude-opus-5-5", MESSAGES)
            self.assertIn("rejected", str(ctx.exception))

    def test_package_missing(self):
        with patch.dict(sys.modules, {"anthropic": None}), patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            with self.assertRaises(LLMProviderError) as ctx:
                call_anthropic("claude-opus-5-5", MESSAGES)
            self.assertIn("pip install anthropic", str(ctx.exception))


class TestReturnedModelId(unittest.TestCase):
    """The *_meta variants also return the model id the API reports, which the generation log stores."""

    def test_anthropic_meta(self):
        sdk = fake_sdk("anthropic", claude_reply("ttl"))
        with patch.dict(sys.modules, {"anthropic": sdk}), patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            self.assertEqual(call_anthropic_meta("claude-opus-5-5", MESSAGES), ("ttl", {"model": "claude-opus-5-5-20260301"}))

    def test_openai_meta(self):
        sdk = fake_sdk("openai", openai_reply("ttl"))
        with patch.dict(sys.modules, {"openai": sdk}), patch.dict("os.environ", {"OPENAI_API_KEY": "k"}):
            self.assertEqual(call_openai_meta("gpt-5.5", MESSAGES), ("ttl", {"model": "gpt-5.5-2026-04-01"}))

    def test_dispatcher_meta_adds_provider_host_and_temperature(self):
        service = LocalLLMService()
        with patch("services.local_llm_service.call_anthropic_meta", return_value=("a", {"model": "claude-x"})),              patch("services.local_llm_service.call_openai_meta", return_value=("o", {"model": "gpt-x"})),              patch.object(LocalLLMService, "_call_kiste_server_meta", return_value=("k", {"model": "qwen-x"})):
            self.assertEqual(service._call_kiste_meta(MESSAGES, model_override="anthropic/claude-opus-5-5"),
                             ("a", {"model": "claude-x", "provider": "anthropic", "host": "api", "temperature": None}))
            self.assertEqual(service._call_kiste_meta(MESSAGES, model_override="openai/gpt-5.5"),
                             ("o", {"model": "gpt-x", "provider": "openai", "host": "api", "temperature": None}))
            self.assertEqual(service._call_kiste_meta(MESSAGES, temperature=0, model_override="Qwen3.6-35B-A3B-MLX-8bit"),
                             ("k", {"model": "qwen-x", "provider": "kiste", "host": "kiste", "temperature": 0}))

    def test_kiste_server_reads_model_from_response(self):
        service = LocalLLMService()
        body = json.dumps({"model": "Qwen3.6-35B-A3B-MLX-8bit", "choices": [{"message": {"content": "ttl"}}]}).encode()

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return body

        with patch("services.local_llm_service.KISTE_API_KEY", "k"), patch("services.local_llm_service.KISTE_API_URL", "https://x/v1"),              patch("services.local_llm_service.urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            text, meta = service._call_kiste_server_meta(MESSAGES, False, 0, "Qwen3.6-35B-A3B-MLX-8bit", None)
        self.assertEqual((text, meta), ("ttl", {"model": "Qwen3.6-35B-A3B-MLX-8bit"}))
        sent = json.loads(urlopen.call_args.args[0].data.decode())
        self.assertEqual(sent["temperature"], 0)  # Step 9: the request body carries temperature 0


class TestOpenAI(unittest.TestCase):

    def test_request_shape(self):
        sdk = fake_sdk("openai", openai_reply('{"rules": []}'))
        with patch.dict(sys.modules, {"openai": sdk}), patch.dict("os.environ", {"OPENAI_API_KEY": "k"}):
            text = call_openai("gpt-5.5", MESSAGES, json_mode=True, reasoning_effort="low")
        self.assertEqual(text, '{"rules": []}')
        call = sdk.calls[0]
        self.assertEqual(call["model"], "gpt-5.5")
        self.assertEqual(call["messages"], MESSAGES)  # system message stays in the list for OpenAI
        self.assertEqual(call["response_format"], {"type": "json_object"})
        self.assertEqual(call["reasoning_effort"], "low")
        self.assertNotIn("temperature", call)  # GPT-5 models accept only their default temperature

    def test_missing_key(self):
        sdk = fake_sdk("openai", openai_reply("x"))
        with patch.dict(sys.modules, {"openai": sdk}), patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            with self.assertRaises(LLMProviderError):
                call_openai("gpt-5.5", MESSAGES)


class TestKisteShapeGenerationOptions(unittest.TestCase):
    """The output limit and Qwen's thinking switch belong to shape generation on Kiste and to nothing else."""

    def test_qwen_on_kiste_gets_the_limit_and_thinking_off(self):
        self.assertEqual(kiste_shape_generation_options("Qwen3.5-9B-MLX-4bit"),
                         {"max_tokens": 4000, "chat_template_kwargs": {"enable_thinking": False}})

    def test_other_kiste_models_get_the_limit_only(self):
        for model in ("gemma-4-26B-A4B-it-QAT-MLX-4bit", "gpt-oss-120b-MXFP4-Q8", "DeepSeek-V4.1-Flash-1017-oQ4e-mtp"):
            self.assertEqual(kiste_shape_generation_options(model), {"max_tokens": 4000}, model)

    def test_cloud_models_get_nothing(self):
        self.assertEqual(kiste_shape_generation_options("anthropic/claude-opus-5-5"), {})
        self.assertEqual(kiste_shape_generation_options("openai/gpt-5.5"), {})

    def test_default_kiste_model_and_the_env_limit(self):
        with patch("services.local_llm_service.MODEL_NAME", "Qwen3.5-9B-MLX-4bit"), \
                patch.dict("os.environ", {"KISTE_SHAPE_MAX_TOKENS": "0"}):
            self.assertEqual(kiste_shape_generation_options(None), {"chat_template_kwargs": {"enable_thinking": False}})
        with patch("services.local_llm_service.MODEL_NAME", "gemma-4-e4b-it-4bit"), \
                patch.dict("os.environ", {"KISTE_SHAPE_MAX_TOKENS": "not a number"}):
            self.assertEqual(kiste_shape_generation_options(None), {"max_tokens": 4000})

    def _sent_body(self, **call):
        body = json.dumps({"model": "m", "choices": [{"message": {"content": "ttl"}}]}).encode()

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return body

        with patch("services.local_llm_service.KISTE_API_KEY", "k"), patch("services.local_llm_service.KISTE_API_URL", "https://x/v1"), \
                patch("services.local_llm_service.urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            LocalLLMService()._call_kiste_meta(MESSAGES, temperature=0, **call)
        return json.loads(urlopen.call_args.args[0].data.decode())

    def test_options_reach_the_kiste_request_only_when_passed(self):
        options = kiste_shape_generation_options("Qwen3.5-9B-MLX-4bit")
        sent = self._sent_body(model_override="Qwen3.5-9B-MLX-4bit", kiste_options=options)
        self.assertEqual((sent["max_tokens"], sent["chat_template_kwargs"]), (4000, {"enable_thinking": False}))
        # every other caller (verification, questions, chat, PDF conversion) passes no options: the body is as before
        plain = self._sent_body(model_override="Qwen3.5-9B-MLX-4bit")
        self.assertEqual(set(plain), {"model", "messages", "temperature"})

    def test_cloud_providers_never_receive_kiste_options(self):
        with patch("services.local_llm_service.call_anthropic_meta", return_value=("a", {"model": "claude-x"})) as claude:
            LocalLLMService()._call_kiste_meta(MESSAGES, model_override="anthropic/claude-opus-5-5",
                                               kiste_options={"max_tokens": 4000})
        self.assertNotIn("max_tokens", str(claude.call_args))


if __name__ == "__main__":
    unittest.main()
