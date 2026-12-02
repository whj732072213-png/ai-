from app.core.fingerprint import fuzz_key, llm_key, normalize_title, rule_key


def test_rule_key_stable_and_field_sensitive():
    a = rule_key(owner="api_spec:1", category="positive", field_loc="query", field_name="page", mutation="none")
    b = rule_key(owner="api_spec:1", category="positive", field_loc="query", field_name="page", mutation="none")
    c = rule_key(owner="api_spec:1", category="positive", field_loc="query", field_name="size", mutation="none")
    d = rule_key(owner="api_spec:1", category="boundary", field_loc="query", field_name="page", mutation="none")
    assert a == b
    assert a != c
    assert a != d


def test_llm_key_normalizes_whitespace():
    a = llm_key(owner="api_spec:1", category="business", title="  Login   token  reuse ")
    b = llm_key(owner="api_spec:1", category="business", title="login token reuse")
    c = llm_key(owner="api_spec:1", category="business", title="login token expire")
    assert a == b
    assert a != c
    assert normalize_title("  A   B ") == "a b"


def test_fuzz_key_stable_and_mutation_sensitive():
    a = fuzz_key(owner="api_spec:1", method="get", path_template="/users/{id}", mutation_class="type")
    b = fuzz_key(owner="api_spec:1", method="get", path_template="/users/{id}", mutation_class="type")
    c = fuzz_key(owner="api_spec:1", method="get", path_template="/users/{id}", mutation_class="range")
    d = fuzz_key(owner="api_spec:1", method="get", path_template="/users/{id}", mutation_class="type")
    assert a == b == d
    assert a != c
