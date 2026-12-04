"""Tests for the derived search index."""

import os
from pathlib import Path

import pytest

from hippocampus_memory.storage.base import BrainBase
from hippocampus_memory.storage.search import SearchIndex


@pytest.fixture
def base(tmp_path: Path) -> BrainBase:
    root = tmp_path / "base"
    (root / "entities/orgs").mkdir(parents=True)
    (root / "knowledge/decisions").mkdir(parents=True)
    (root / "README.md").write_text("# Not part of the base\n", encoding="utf-8")
    (root / ".hidden").mkdir()
    (root / ".hidden/note.md").write_text("---\ntype: fact\n---\n# Hidden\n", encoding="utf-8")
    return BrainBase(root)


def write(base: BrainBase, relative_path: str, text: str) -> None:
    base.write(relative_path, text)


def note(type_: str, body: str, aliases: str = "[]") -> str:
    return f"---\ntype: {type_}\naliases: {aliases}\nauthor: atlas\n---\n{body}\n"


def test_refresh_indexes_the_notes_and_nothing_else(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client."))
    write(base, "knowledge/decisions/pricing.md", note("decision", "# Pricing\n\nFixed price."))
    write(base, "index.md", "---\ntype: index\n---\n# Base\n")

    stats = index.refresh(base)

    assert stats.indexed == 3 and stats.removed == 0
    assert index.stats() == {"notes": 3, "by_type": {"decision": 1, "index": 1, "org": 1}}
    assert index.resolve("acme").relative_path == "entities/orgs/acme.md"
    assert index.resolve("hidden") is None
    assert index.known_ids() == {"acme", "pricing", "index"}


def test_refresh_reads_only_what_changed_and_forgets_what_was_removed(
    base: BrainBase, tmp_path: Path
):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client."))
    write(base, "entities/orgs/other.md", note("org", "# Other\n\nAnother client."))
    index.refresh(base)

    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nNow with a renewal."))
    (base.root / "entities/orgs/other.md").unlink()
    stats = index.refresh(base)

    assert stats == type(stats)(indexed=1, removed=1)
    assert index.resolve("other") is None
    assert [hit["id"] for hit in index.search("renewal")] == ["acme"]


def test_search_finds_words_in_bodies_titles_and_aliases(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client.", "[Acme Corp]"))
    write(base, "knowledge/decisions/pricing.md", note("decision", "# Pricing\n\nFixed price."))

    index.refresh(base)

    assert [hit["id"] for hit in index.search("client")] == ["acme"]
    assert [hit["id"] for hit in index.search("pricing")] == ["pricing"]
    assert [hit["id"] for hit in index.search("acme corp")] == ["acme"]


def test_search_ignores_accents_and_letter_case(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(
        base,
        "knowledge/decisions/pricing.md",
        note("decision", "# Decisão de preço\n\nPreço fixo."),
    )

    index.refresh(base)

    assert [hit["id"] for hit in index.search("DECISAO")] == ["pricing"]
    assert [hit["id"] for hit in index.search("preco")] == ["pricing"]


def test_search_can_be_restricted_to_one_type(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/pricing.md", note("org", "# Pricing\n\nA client."))
    write(base, "knowledge/decisions/fixed-price.md", note("decision", "# Pricing\n\nFixed."))

    index.refresh(base)

    assert {hit["id"] for hit in index.search("pricing")} == {"fixed-price", "pricing"}
    assert [hit["id"] for hit in index.search("pricing", "decision")] == ["fixed-price"]


def test_a_note_whose_id_is_the_query_comes_first(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/pricing.md", note("org", "# Pricing\n\nA client."))
    write(
        base,
        "knowledge/decisions/pricing-model.md",
        note("decision", "# Pricing model\n\nPricing is fixed. Pricing is simple."),
    )

    index.refresh(base)

    hits = index.search("pricing")

    assert hits[0]["id"] == "pricing"
    assert ">>Pricing<<" in hits[1]["snippet"]


def test_search_wants_every_word_and_settles_for_any(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client."))
    write(
        base, "knowledge/decisions/renewal.md", note("decision", "# Renewal\n\nRenew the contract.")
    )

    index.refresh(base)

    # No note has both words, so the search settles for notes with either one.
    assert {hit["id"] for hit in index.search("acme renewal")} == {"acme", "renewal"}

    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client with a renewal."))
    index.refresh(base)
    assert [hit["id"] for hit in index.search("acme renewal")] == ["acme"]
    assert {hit["id"] for hit in index.search("contract client")} == {"acme", "renewal"}


def test_an_empty_query_returns_the_most_recently_changed_notes(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client."))
    write(base, "entities/orgs/zeta.md", note("org", "# Zeta\n\nAnother client."))
    for name, moment in (("acme", 1_000_000_000), ("zeta", 2_000_000_000)):
        os.utime(base.root / f"entities/orgs/{name}.md", ns=(moment, moment))
    index.refresh(base)

    recent = index.search("   ")

    assert recent[0]["id"] == "zeta"
    assert [hit["id"] for hit in index.search("", "decision")] == []


def test_with_text_returns_the_notes_that_may_contain_a_text(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client."))
    write(base, "knowledge/decisions/renewal.md", note("decision", "# Renewal\n\nFor [[acme]]."))
    write(base, "knowledge/decisions/other.md", note("decision", "# Other\n\nUnrelated."))

    index.refresh(base)

    assert "renewal" in [meta.id for meta in index.with_text("acme")]
    assert "other" not in [meta.id for meta in index.with_text("acme")]


def test_ids_shared_by_more_than_one_file_are_reported(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nOne."))
    write(base, "entities/projects/acme.md", note("project", "# Acme\n\nTwo."))

    index.refresh(base)

    assert index.duplicates() == {"acme": ["entities/orgs/acme.md", "entities/projects/acme.md"]}
    assert index.resolve("acme").relative_path == "entities/orgs/acme.md"


def test_search_still_works_without_full_text_support(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(base, "entities/orgs/acme.md", note("org", "# Acme\n\nA client with a renewal."))
    index.refresh(base)

    index.fts_enabled = False

    hits = index.search("client renewal")

    assert [hit["id"] for hit in hits] == ["acme"]
    assert "renewal" in hits[0]["snippet"]
    assert "other" not in [meta.id for meta in index.with_text("acme")]


def test_search_can_be_restricted_to_a_frontmatter_field(base: BrainBase, tmp_path: Path):
    index = SearchIndex(tmp_path / "index.sqlite3")
    write(
        base,
        "entities/orgs/pricing.md",
        "---\ntype: org\nauthor: atlas\npersona: marketing\n---\n# Pricing\n\nA client.\n",
    )
    write(
        base,
        "knowledge/decisions/fixed-price.md",
        "---\ntype: decision\nauthor: atlas\npersona: finance\n---\n# Pricing\n\nFixed.\n",
    )
    write(base, "knowledge/decisions/other.md", note("decision", "# Pricing\n\nOther."))
    index.refresh(base)

    assert {hit["id"] for hit in index.search("pricing")} == {"fixed-price", "other", "pricing"}
    marketing = ("persona", "marketing")
    assert [hit["id"] for hit in index.search("pricing", field=marketing)] == ["pricing"]
    assert [hit["id"] for hit in index.search("pricing", "decision", field=marketing)] == []
    assert [hit["id"] for hit in index.search("", field=marketing)] == ["pricing"]
    assert index.search("pricing", field=("persona", "nobody")) == []

    index.fts_enabled = False

    assert [hit["id"] for hit in index.search("pricing", field=marketing)] == ["pricing"]
