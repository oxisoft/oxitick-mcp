import pytest

from oxitick_mcp.config import ConfigError, load


def base_env(**overrides):
    env = {
        "OXITICK_SERVER_URL": "https://oxitick.example.com",
        "OXITICK_TOKEN": "oxt_" + "a" * 43,
    }
    env.update(overrides)
    return env


def test_loads_a_valid_configuration():
    config = load(base_env())
    assert config.server_url == "https://oxitick.example.com"
    assert not config.read_only


def test_trailing_slash_is_dropped():
    # Otherwise every request path ends up with a double slash, which some
    # proxies redirect and others 404.
    config = load(base_env(OXITICK_SERVER_URL="https://oxitick.example.com/"))
    assert config.server_url == "https://oxitick.example.com"


@pytest.mark.parametrize("missing", ["OXITICK_SERVER_URL", "OXITICK_TOKEN"])
def test_missing_settings_are_refused_with_a_useful_message(missing):
    env = base_env()
    del env[missing]
    with pytest.raises(ConfigError) as error:
        load(env)
    assert missing in str(error.value)


def test_an_account_password_is_not_mistaken_for_a_token():
    # The usual mistake, and "invalid token" from the server would send someone
    # looking in entirely the wrong place.
    with pytest.raises(ConfigError) as error:
        load(base_env(OXITICK_TOKEN="hunter2"))
    assert "oxt_" in str(error.value)


def test_plaintext_http_to_the_internet_is_refused():
    # A bearer credential in cleartext on every hop between here and there.
    with pytest.raises(ConfigError) as error:
        load(base_env(OXITICK_SERVER_URL="http://oxitick.example.com"))
    assert "cleartext" in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:15773",
        "http://127.0.0.1:15773",
        "http://192.168.1.50:15773",
        "http://10.0.0.4:15773",
        "http://oxitick.local:15773",
    ],
)
def test_plaintext_http_is_allowed_on_a_local_network(url):
    # Refusing this would make the ordinary self-hosted setup impossible for no
    # security gain.
    assert load(base_env(OXITICK_SERVER_URL=url)).server_url == url


def test_insecure_http_can_be_opted_into_deliberately():
    config = load(
        base_env(
            OXITICK_SERVER_URL="http://oxitick.example.com",
            OXITICK_ALLOW_INSECURE="1",
        )
    )
    assert config.server_url == "http://oxitick.example.com"


def test_read_only_is_off_unless_asked_for():
    assert not load(base_env()).read_only
    assert load(base_env(OXITICK_READ_ONLY="1")).read_only


def test_the_version_is_single_sourced():
    """One version, in one place.

    It appears in three: the package, the MCP handshake, and the distribution
    metadata. Hand-maintained copies drift, and the symptom is a client's logs
    disagreeing with what is actually installed — which is exactly the thing
    someone reaches for when a version-specific bug is suspected.
    """
    from importlib.metadata import version

    from oxitick_mcp import __version__
    from oxitick_mcp.server import SERVER_VERSION

    assert SERVER_VERSION == __version__
    assert version("oxitick-mcp") == __version__
