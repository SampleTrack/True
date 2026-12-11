import re

from database.ia_filterdb import (
    build_search_regex,
    normalise_query,
)


def test_normalise_query_keeps_unicode():
    assert normalise_query("  पुष्पा   2  ") == "पुष्पा 2"


def test_regex_characters_are_literal():
    pattern = build_search_regex("Movie (2026) [Hindi]")
    assert pattern is not None
    assert pattern.search("Movie (2026) [Hindi] 1080p")


def test_regex_payload_does_not_match_everything():
    pattern = build_search_regex(".*")
    assert pattern is not None
    assert pattern.search("ordinary movie") is None
    assert pattern.search("file .* name") is not None


def test_empty_query_has_no_pattern():
    assert build_search_regex("    ") is None


def test_multiple_tokens_allow_separators():
    pattern = build_search_regex("spider man")
    assert pattern is not None
    assert pattern.search("Spider-Man 1080p")
    assert pattern.search("Spider_Man 720p")


def test_regex_compiles_for_unbalanced_input():
    pattern = build_search_regex("((([")
    assert isinstance(pattern, re.Pattern)
