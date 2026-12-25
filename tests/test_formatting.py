from app.db.media import FileDoc
from app.services.formatting import (
    button_label,
    esc,
    format_file_caption,
    get_size,
    normalise_query,
)


def sample_file():
    return FileDoc(
        file_unique_id="unique",
        file_id="file",
        file_name="Movie <Final> & Extras.mkv",
        file_size=1_048_576,
        caption="<b>unsafe caption</b>",
    )


def test_html_escaping():
    assert esc("A < B & C") == "A &lt; B &amp; C"


def test_caption_values_are_escaped():
    caption = format_file_caption("{file_name}\n{file_caption}", sample_file())
    assert "<Final>" not in caption
    assert "&lt;Final&gt;" in caption
    assert "<b>unsafe" not in caption


def test_caption_falls_back_on_bad_template():
    caption = format_file_caption("{unknown_field}", sample_file())
    assert "<code>Movie &lt;Final&gt; &amp; Extras.mkv</code>" == caption


def test_button_label_is_bounded():
    label = button_label("x" * 200, "1 MB", limit=55)
    assert len(label) <= 55
    assert label.endswith("…")


def test_size_formatting():
    assert get_size(1024) == "1.00 KB"
    assert get_size(None) == "0.00 B"


def test_query_normalisation_preserves_punctuation_and_unicode():
    assert normalise_query("  K.G.F   हिंदी  ") == "K.G.F हिंदी"
