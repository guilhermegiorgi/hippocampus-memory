"""The workstream-title rule: the plain name of an area, short, without a date, in Portuguese."""

from __future__ import annotations

import pytest

from hippocampus_memory.rules.titles import exceptions_from, title_issues, title_problems

#: Titles in the shapes the convention asks for: the plain name of an area or a
#: product, and children titled "Área: assunto". Made up for the test.
GOOD_TITLES = [
    "Equipe de vendas",
    "Equipe de vendas: estado em maio (histórico)",
    "Compras e P&D: divisão de trabalho",
    "Zip",
    "Acme Startups",
    "Curso de pães para iniciantes",
    "Escola Norte: turma B7, leitura e redação",
    "Escola Norte: turma C3, vídeos com IA",
    "Instagram da loja: métricas",
    "Site exemplo.com",
    "Padaria: Pix no tablet",
    "Estoque: melhorias do serviço",
    "API Horizonte",
    "Vi.La: contrato ANUAL",
    "Serviço de RAG",
    "Oficina de IA para padeiros",
    "Base de conhecimento do WhatsApp",
]


@pytest.mark.parametrize("title", GOOD_TITLES)
def test_titles_in_the_convention_pass(title):
    assert title_problems(title) == []


@pytest.mark.parametrize(
    "title",
    [
        "Keep Escola Norte classes in 2027",
        'Build Acme Agro (formerly "agente-acme")',
    ],
)
def test_the_old_titles_fail(title):
    # The base lists its product names in the index, as the owner's base does.
    assert title_problems(title, exceptions_from({"title_exceptions": ["Acme Agro"]}))


@pytest.mark.parametrize(
    ("title", "problem"),
    [
        ("Escola Norte 2027", "date or a year"),
        ("Loja: revisão de 2026-11-30", "date or a year"),
        ("Padaria: entrega 12/03", "date or a year"),
        ("Padaria: " + "validação " * 6, "characters"),
        ("Padaria (servidor local com reconhecimento facial)", "parentheses"),
        ("Launch the store with the new menu", "English"),
    ],
)
def test_each_part_of_the_rule(title, problem):
    assert any(problem in item for item in title_problems(title))


def test_the_parentheses_may_hold_up_to_three_words():
    assert title_problems("Padaria (servidor local novo)") == []


def test_an_exception_does_not_count_as_english():
    # "Keep the Table" is a made-up brand whose words are on the English list.
    assert title_problems("Keep the Table") != []
    assert title_problems("Keep the Table", ("Keep the Table",)) == []
    assert title_problems("Curso de IA") == []


def test_the_index_adds_exceptions():
    exceptions = exceptions_from({"title_exceptions": ["Build the Future"]})

    assert title_problems("Build the Future") != []
    assert title_problems("Build the Future", exceptions) == []
    assert exceptions_from({"title_exceptions": "Build the Future"}) == exceptions
    assert exceptions_from(None) == exceptions_from({})


def test_the_issue_is_a_warning_that_names_the_convention():
    (issue,) = title_issues("Keep Escola Norte classes in 2027", "workstreams/active/x.md")
    payload = issue.to_dict()

    assert payload["code"] == "workstream-title"
    assert payload["severity"] == "warning"
    assert payload["path"] == "workstreams/active/x.md"
    assert "workstream-title-convention" in payload["message"]


def test_the_lint_reports_a_workstream_that_breaks_the_rule(service, owner):
    service.write_note(
        owner, "loja", "workstream", "# Loja\n\nA loja.", fields={"status": "active"}
    )
    service.write_note(
        owner,
        "escola-norte",
        "workstream",
        "# Keep Escola Norte classes in 2027\n\nAs aulas.",
        fields={"status": "active"},
    )

    report = service.lint()
    titles = [issue for issue in report["issues"] if issue["code"] == "workstream-title"]

    assert [issue["path"] for issue in titles] == ["workstreams/active/escola-norte.md"]
    assert titles[0]["severity"] == "warning"
    assert report["summary"]["workstream-title"] == 1


def test_the_lint_reads_exceptions_from_the_index(service, owner, base_root):
    index = (base_root / "index.md").read_text(encoding="utf-8")
    (base_root / "index.md").write_text(
        index.replace("curator: atlas\n", "curator: atlas\ntitle_exceptions: [Build the Future]\n"),
        encoding="utf-8",
    )
    service.write_note(
        owner,
        "futuro",
        "workstream",
        "# Build the Future\n\nUm projeto.",
        fields={"status": "active"},
    )

    codes = [issue["code"] for issue in service.lint()["issues"]]

    assert "workstream-title" not in codes


def test_writing_a_workstream_warns_without_blocking(service, owner):
    result = service.write_note(
        owner,
        "escola-norte",
        "workstream",
        "# Keep Escola Norte classes in 2027\n\nAs aulas.",
        fields={"status": "active"},
    )

    assert result["note"]["id"] == "escola-norte"
    assert [warning["code"] for warning in result["warnings"]] == ["workstream-title"]
    assert result["warnings"][0]["severity"] == "warning"


def test_a_good_title_or_another_type_writes_without_warnings(service, owner):
    good = service.write_note(
        owner, "escola", "workstream", "# Escola Norte\n\nAs aulas.", fields={"status": "active"}
    )
    other = service.write_note(owner, "acme", "org", "# Keep the 2027 deal\n\nA client.")

    assert good["warnings"] == []
    assert other["warnings"] == []
