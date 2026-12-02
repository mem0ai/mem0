"""Regression tests for ``_clean_text`` markdown/prefix stripping.

These helpers are pure (no spaCy model required), so they run even when the
``en_core_web_sm`` model is unavailable.
"""


class TestCleanText:
    def test_bold_wrapped_text(self):
        from mem0.utils.entity_extraction import _clean_text

        assert _clean_text("**Foo**") == "Foo"

    def test_numbered_plain_text(self):
        from mem0.utils.entity_extraction import _clean_text

        assert _clean_text("1. Foo") == "Foo"

    def test_numbered_bold_text(self):
        from mem0.utils.entity_extraction import _clean_text, _has_artifacts

        cleaned = _clean_text("1. **Foo**")
        assert cleaned == "Foo"
        assert _has_artifacts(cleaned) is False

    def test_bold_text_with_trailing_colon(self):
        from mem0.utils.entity_extraction import _clean_text, _has_artifacts

        cleaned = _clean_text("**Foo**:")
        assert cleaned == "Foo"
        assert _has_artifacts(cleaned) is False

    def test_bold_wrapped_numbered_text(self):
        from mem0.utils.entity_extraction import _clean_text

        assert _clean_text("**1. Foo**") == "Foo"

    def test_plain_text_unchanged(self):
        from mem0.utils.entity_extraction import _clean_text

        assert _clean_text("Machine Learning") == "Machine Learning"

    def test_trailing_colon_stripped(self):
        from mem0.utils.entity_extraction import _clean_text

        assert _clean_text("Foo:") == "Foo"
