from fleet_worker import ollama


def test_a_type_list_accepts_each_listed_type_and_refuses_others():
    schema = {"type": "object", "properties": {"speaker": {"type": ["string", "null"]}}}
    assert ollama.validate_doc({"speaker": None}, schema) == []
    assert ollama.validate_doc({"speaker": "spk-01"}, schema) == []
    assert ollama.validate_doc({"speaker": 3}, schema) == ["$.speaker: expected string or null"]


def test_ollama_and_packaged_do_not_import_pyav():
    import inspect

    from fleet_worker import packaged

    for module in (ollama, packaged):
        source = inspect.getsource(module)
        assert "import av" not in source and "from .pass1" not in source
