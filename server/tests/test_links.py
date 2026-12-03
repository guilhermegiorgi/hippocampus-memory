"""Tests for the extraction of ``[[id]]`` links."""

from hippocampus_memory.domain.links import extract_links, strip_code


def test_ids_are_returned_in_order_without_repeats():
    text = "See [[acme]] and [[pricing]], then [[acme]] again."

    assert extract_links(text) == ["acme", "pricing"]


def test_labels_and_headings_are_reduced_to_the_id():
    text = "[[acme|the client]] and [[acme#pricing]] and [[ pricing ]]"

    assert extract_links(text) == ["acme", "pricing"]


def test_code_is_ignored_because_it_shows_the_syntax_as_an_example():
    text = (
        "A real link: [[acme]].\n"
        "\n"
        "```markdown\n"
        "[[in-a-fence]]\n"
        "```\n"
        "Use `[[inline]]` for links.\n"
        "\n"
        "~~~\n"
        "[[in-a-tilded-fence]]\n"
        "~~~\n"
        "After the fences: [[last]].\n"
    )

    assert extract_links(text) == ["acme", "last"]


def test_empty_targets_are_dropped():
    assert extract_links("[[]] [[ ]] [[acme]]") == ["acme"]


def test_strip_code_keeps_the_lines_that_are_not_code():
    text = "keep one\n```\ndrop\n```\nkeep `this` out\n"

    assert strip_code(text).splitlines() == ["keep one", "keep  out"]
