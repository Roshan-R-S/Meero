from core.context_budget import trim_to_token_budget


def test_context_budget_keeps_only_the_configured_number_of_tokens():
    text = "one two three four five"

    assert trim_to_token_budget(text, 3) == "three four five"
    assert trim_to_token_budget(text, 0) == ""
