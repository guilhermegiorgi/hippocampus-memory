"""Tests for the configuration and for putting the pieces together."""

import json
import re
from pathlib import Path

import pytest

import hippocampus_memory.config
from hippocampus_memory.composition import build_service
from hippocampus_memory.config import ConfigurationError, Settings
from hippocampus_memory.domain.errors import StorageError

AGENTS = [{"agent": "guilherme", "role": "owner", "token": "owner-token-0123456789"}]


def test_the_defaults():
    settings = Settings.from_env({})

    assert settings.base_path == Path.cwd()
    assert settings.data_dir is None
    assert settings.index_path == Path.cwd() / ".hippocampus" / "index.sqlite3"
    assert settings.require_auth is True
    assert settings.git_mode == "auto"
    assert (settings.host, settings.port, settings.log_level) == ("127.0.0.1", 8000, "info")
    # Without a key, the service runs but does not embed anything.
    assert settings.embedding_api_key is None
    assert settings.embedding_provider == "voyage"
    assert settings.embedding_model is None
    assert settings.embedding_url is None
    assert settings.vectors_store_path == Path.cwd() / ".hippocampus" / "vectors.sqlite3"


def test_every_setting_is_read_from_the_environment():
    settings = Settings.from_env(
        {
            "HIPPOCAMPUS_BASE": "/srv/brain",
            "HIPPOCAMPUS_DATA_DIR": "/var/cache/brain",
            "HIPPOCAMPUS_AGENTS_FILE": "/etc/brain/agents.yml",
            "HIPPOCAMPUS_EMBEDDING_PROVIDER": "openai",
            "HIPPOCAMPUS_EMBEDDING_API_KEY": "set-by-the-environment",
            "HIPPOCAMPUS_EMBEDDING_MODEL": "text-embedding-3-large",
            "HIPPOCAMPUS_EMBEDDING_URL": "http://127.0.0.1:8080/v1/embeddings",
            "HIPPOCAMPUS_VECTORS_STORE": "/var/cache/brain/vectors.sqlite3",
            "HIPPOCAMPUS_REQUIRE_AUTH": "false",
            "HIPPOCAMPUS_GIT": "off",
            "HIPPOCAMPUS_HOST": "0.0.0.0",
            "HIPPOCAMPUS_PORT": "9000",
            "HIPPOCAMPUS_LOG_LEVEL": "DEBUG",
        }
    )

    assert settings.base_path == Path("/srv/brain")
    assert settings.index_path == Path("/var/cache/brain/index.sqlite3")
    assert settings.agents_file == Path("/etc/brain/agents.yml")
    assert settings.embedding_provider == "openai"
    assert settings.embedding_api_key == "set-by-the-environment"
    assert settings.embedding_model == "text-embedding-3-large"
    assert settings.embedding_url == "http://127.0.0.1:8080/v1/embeddings"
    assert settings.vectors_store_path == Path("/var/cache/brain/vectors.sqlite3")
    assert settings.require_auth is False
    assert settings.git_mode == "off"
    assert (settings.host, settings.port, settings.log_level) == ("0.0.0.0", 9000, "debug")


def test_a_blank_variable_counts_as_unset():
    settings = Settings.from_env({"HIPPOCAMPUS_BASE": "   ", "HIPPOCAMPUS_AGENTS": ""})

    assert settings.base_path == Path.cwd()
    assert settings.agents_json is None


@pytest.mark.parametrize(
    "name, value",
    [("PORT", "abc"), ("REQUIRE_AUTH", "maybe"), ("GIT", "sometimes")],
)
def test_a_value_of_the_wrong_kind_is_refused_before_the_server_starts(name: str, value: str):
    with pytest.raises(ConfigurationError) as exc:
        if name == "GIT":
            Settings(git_mode=value).validate()
        else:
            Settings.from_env({f"HIPPOCAMPUS_{name}": value})

    assert exc.value.variable == name
    assert f"HIPPOCAMPUS_{name}" in str(exc.value)


def test_authentication_requires_at_least_one_agent(tmp_path: Path):
    with pytest.raises(ConfigurationError, match="no agent is declared"):
        Settings(base_path=tmp_path).validate()

    Settings(base_path=tmp_path, agents_file=tmp_path / "agents.yml").validate()
    Settings(base_path=tmp_path, agents_json="[]").validate()
    Settings(base_path=tmp_path, require_auth=False).validate()


def test_agents_can_be_declared_as_json_text():
    settings = Settings(agents_json=json.dumps(AGENTS))

    store = settings.load_agents()

    assert store.authenticate("owner-token-0123456789").id == "guilherme"


def test_agents_can_be_declared_in_a_yaml_file(tmp_path: Path):
    agents_file = tmp_path / "agents.yml"
    agents_file.write_text(
        "- agent: guilherme\n  role: owner\n  token: owner-token-0123456789\n", encoding="utf-8"
    )

    store = Settings(agents_file=agents_file).load_agents()

    assert store.authenticate("owner-token-0123456789").id == "guilherme"


def test_the_agents_file_wins_over_the_declaration_in_the_environment(tmp_path: Path):
    agents_file = tmp_path / "agents.yml"
    agents_file.write_text(
        "- agent: atlas\n  role: curator\n  token: curator-token-0123456\n", encoding="utf-8"
    )
    settings = Settings(
        agents_file=agents_file,
        agents_json=json.dumps(
            [{"agent": "other", "role": "owner", "token": "owner-token-0123456789"}]
        ),
    )

    store = settings.load_agents()

    assert store.authenticate("curator-token-0123456").id == "atlas"
    assert store.authenticate("owner-token-0123456789") is None


def test_no_agents_are_loaded_when_authentication_is_off(tmp_path: Path):
    assert Settings(base_path=tmp_path, require_auth=False).load_agents() is None


@pytest.mark.parametrize(
    "text",
    ["not yaml: [", "- agent: bot\n  role: admin\n  token: x\n", ""],
)
def test_an_invalid_agents_declaration_is_a_configuration_error(tmp_path: Path, text: str):
    agents_file = tmp_path / "agents.yml"
    agents_file.write_text(text, encoding="utf-8")

    with pytest.raises(ConfigurationError, match="agents declaration is not valid"):
        Settings(agents_file=agents_file).load_agents()


def test_a_missing_agents_file_is_a_configuration_error(tmp_path: Path):
    settings = Settings(agents_file=tmp_path / "absent.yml")

    with pytest.raises(ConfigurationError, match="cannot read the agents file") as missing:
        settings.load_agents()

    # The error says how to create the file.
    assert "role: owner" in str(missing.value.hint)


def test_agents_given_as_text_are_used_when_the_named_file_does_not_exist(tmp_path: Path):
    """A panel can only set variables, while the image of the container names a file."""
    settings = Settings(
        agents_file=tmp_path / "absent.yml",
        agents_json=json.dumps(
            [{"agent": "atlas", "role": "curator", "token": "curator-token-0123456789"}]
        ),
    )

    store = settings.load_agents()

    assert store is not None
    assert [agent.id for agent in store.agents()] == ["atlas"]


def test_the_file_of_agents_is_used_when_it_exists_beside_the_text(tmp_path: Path):
    agents_file = tmp_path / "agents.yml"
    agents_file.write_text(
        "- agent: atlas\n  role: curator\n  token: curator-token-0123456\n", encoding="utf-8"
    )
    settings = Settings(
        agents_file=agents_file,
        agents_json=json.dumps([{"agent": "other", "role": "owner", "token": "another-token"}]),
    )

    store = settings.load_agents()

    assert store is not None
    assert [agent.id for agent in store.agents()] == ["atlas"]


def test_a_base_folder_that_does_not_exist_is_refused(tmp_path: Path):
    with pytest.raises(StorageError, match="does not exist"):
        build_service(Settings(base_path=tmp_path / "absent", agents_json="[]"))


def test_the_service_is_built_from_the_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "index.md").write_text("---\ntype: index\n---\n# Base\n", encoding="utf-8")
    monkeypatch.setenv("HIPPOCAMPUS_BASE", str(tmp_path))
    monkeypatch.setenv("HIPPOCAMPUS_DATA_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("HIPPOCAMPUS_AGENTS", json.dumps(AGENTS))

    service, index = build_service(Settings.from_env())

    try:
        assert service.stats()["notes"] == 1
        assert service.base.root == tmp_path
        assert (tmp_path / "cache/index.sqlite3").is_file()
    finally:
        index.close()


def test_env_example_lists_every_variable_of_the_service():
    """A person runs the service from ``env.example``, so it cannot fall behind the settings."""
    source = Path(hippocampus_memory.config.__file__).read_text(encoding="utf-8")
    example = (Path(__file__).parents[1] / "env.example").read_text(encoding="utf-8")

    read = set(re.findall(r'read[a-z_]*\("([A-Z_]+)"', source))
    listed = set(re.findall(r"HIPPOCAMPUS_([A-Z_]+)", example))

    assert read
    assert read <= listed
