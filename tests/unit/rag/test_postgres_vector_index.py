from offline_rag.rag.infrastructure.postgres_vector_index import vector_literal


def test_writes_the_pgvector_text_form_when_given_an_embedding() -> None:
    assert vector_literal((0.5, -1.0, 2.0)) == "[0.5,-1.0,2.0]"


def test_keeps_full_float_precision_when_writing_a_vector() -> None:
    value = 0.1234567890123
    assert vector_literal((value,)) == f"[{value!r}]"
