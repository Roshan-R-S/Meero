from core.prompt_templates import (
    build_external_payload,
    build_llama3_prompt,
    build_local_prompt,
    build_mistral_prompt,
    clean_llm_response,
)


def test_llama3_prompt_includes_summary_and_recent_history_only():
    history = [(f"q{i}", f"a{i}") for i in range(7)]

    prompt = build_llama3_prompt("current question", history, memory_summary="older facts")

    assert "Memory summary:\nolder facts" in prompt
    assert "Do not claim you performed desktop actions" in prompt
    assert "q0" not in prompt
    assert "q1" not in prompt
    assert "q2" in prompt
    assert "current question" in prompt
    assert prompt.endswith("<|start_header_id|>assistant<|end_header_id|>\n\n")


def test_external_payload_keeps_structured_context():
    payload = build_external_payload("hello", [("q", "a")], memory_summary="summary")

    assert payload["input"] == "hello"
    assert payload["history"] == [("q", "a")]
    assert payload["memory_summary"] == "summary"
    assert "Meero" in payload["system"]


def test_mistral_prompt_uses_inst_format_and_recent_history_only():
    history = [(f"q{i}", f"a{i}") for i in range(7)]

    prompt = build_mistral_prompt("current question", history, memory_summary="older facts")

    assert prompt.startswith("<s>[INST]")
    assert "Memory summary:\nolder facts" in prompt
    assert "q0" not in prompt
    assert "q1" not in prompt
    assert "q2" in prompt
    assert "current question" in prompt
    assert prompt.endswith("[INST] current question [/INST]")


def test_local_prompt_selects_mistral_for_mistral_models():
    prompt = build_local_prompt("mistral-7b-instruct-v0.1.Q5_K_M.gguf", "hello")

    assert prompt.startswith("<s>[INST]")
    assert "<|start_header_id|>" not in prompt


def test_clean_llm_response_strips_prompt_artifacts():
    raw = (
        "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n"
        "You are Meero, Roshan's private AI assistant. <|eot_id|>"
        "<|start_header_id|>user<|end_header_id|>\n\nhello<|eot_id|>"
        "<|start_header_id|>assistant<|end_header_id|>\n\nHi there!"
    )

    assert clean_llm_response(raw) == "Hi there!"


def test_clean_llm_response_strips_history_and_reserved_tokens():
    raw = (
        "User: what is the meaning of life | Meero: The meaning of life is to find your purpose and make a difference in this world. "
        "User: tell me another joke | Meero: Why don't eggs tell jokes? They'd crack each other up! "
        "<|reserved_special_token_46|>"
    )

    assert clean_llm_response(raw) == "Why don't eggs tell jokes? They'd crack each other up!"
