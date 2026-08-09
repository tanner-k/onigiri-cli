from pathlib import Path

import pytest

from onigiri import config


def test_defaults_when_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    settings = config.load()
    assert settings.ntfy_server == "https://ntfy.sh"
    assert settings.ntfy_topic is None
    assert settings.ntfy_cache is False
    assert settings.ics_port == 8765


def test_config_path_follows_onigiri_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    assert config.config_path() == tmp_path / "config.toml"
    # Reading a path must not create it.
    assert not (tmp_path / "config.toml").exists()


def test_loads_every_field(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[ntfy]\n'
        'server = "https://ntfy.example.invalid"\n'
        'topic = "test-topic-placeholder"\n'
        'cache = true\n'
        '\n'
        '[ics]\n'
        'port = 9999\n',
        encoding="utf-8",
    )
    settings = config.load()
    assert settings.ntfy_server == "https://ntfy.example.invalid"
    assert settings.ntfy_topic == "test-topic-placeholder"
    assert settings.ntfy_cache is True
    assert settings.ics_port == 9999


def test_partial_file_keeps_other_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[ntfy]\ntopic = "only-a-topic"\n', encoding="utf-8"
    )
    settings = config.load()
    assert settings.ntfy_topic == "only-a-topic"
    assert settings.ntfy_server == "https://ntfy.sh"
    assert settings.ics_port == 8765


def test_malformed_toml_names_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[ntfy\ntopic =", encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml"):
        config.load()


def test_wrong_type_names_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('[ics]\nport = "8765"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[ics\]\.port"):
        config.load()


def test_bool_is_not_accepted_as_an_int(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # isinstance(True, int) is True in Python. An exact type check is what
    # keeps `port = true` from becoming port 1.
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[ics]\nport = true\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[ics\]\.port"):
        config.load()


def test_explicit_path_overrides_home(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere.toml"
    elsewhere.write_text('[ntfy]\ntopic = "explicit"\n', encoding="utf-8")
    assert config.load(elsewhere).ntfy_topic == "explicit"


@pytest.mark.parametrize("value", ["0", '""', "false"])
def test_a_falsy_non_table_section_is_still_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # `get(k) or {}` would fold these into an empty table and quietly return
    # defaults, which is the one wrong-typed key that would not raise.
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(f"ntfy = {value}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[ntfy\] must be a table"):
        config.load()


def test_settings_is_frozen() -> None:
    settings = config.Settings()
    with pytest.raises(Exception):
        settings.ntfy_topic = "nope"  # type: ignore[misc]


def test_voice_defaults_when_absent(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[ntfy]\ntopic = 'x'\n", encoding="utf-8")
    voice = config.load(path).voice
    assert voice.backend == "parakeet"
    assert voice.project == "INBOX"
    assert voice.min_words == 3
    assert ("note to self", "note") in voice.prefixes


def test_voice_overrides_are_read(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[voice]\n"
        "backend = 'whisper-cpp'\n"
        "transcribe = 'whisper-cli -oj -of {out} -f {audio}'\n"
        "min_words = 5\n"
        "project = 'VOICE'\n",
        encoding="utf-8",
    )
    voice = config.load(path).voice
    assert voice.backend == "whisper-cpp"
    assert voice.transcribe == "whisper-cli -oj -of {out} -f {audio}"
    assert voice.min_words == 5
    assert voice.project == "VOICE"


def test_voice_prefixes_are_flattened_and_lowercased(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[voice.prefixes]\ntask = ['TODO', 'remind me to']\ngoal = ['goal']\n",
        encoding="utf-8",
    )
    assert config.load(path).voice.prefixes == (
        ("todo", "task"),
        ("remind me to", "task"),
        ("goal", "goal"),
    )


def test_voice_prefix_kind_must_be_known(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[voice.prefixes]\nepic = ['ship it']\n", encoding="utf-8")
    with pytest.raises(ValueError, match="epic"):
        config.load(path)


def test_voice_min_words_must_be_an_int(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[voice]\nmin_words = 'three'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="min_words must be int"):
        config.load(path)


def test_voice_project_accepts_an_alphanumeric_namespace(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[voice]\nproject = 'VOICE2'\n", encoding="utf-8")
    assert config.load(path).voice.project == "VOICE2"


@pytest.mark.parametrize("bad", ["voice-memos", "voice memos", "in_box", ""])
def test_voice_project_rejects_a_namespace_keys_cannot_scan(
    tmp_path: Path, bad: str
) -> None:
    # keys.next_key scans with ^([A-Za-z0-9]+)(?:-(\d+))?$. A namespace outside
    # that shape makes every existing key invisible, so the counter stays at 0
    # and the second capture collides on item.key. Caught at load instead.
    path = tmp_path / "config.toml"
    path.write_text(f"[voice]\nproject = '{bad}'\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[voice\].project"):
        config.load(path)


def test_voice_project_shape_matches_keys_next_key() -> None:
    # config duplicates the pattern rather than importing keys, because config
    # depends on nothing inside onigiri. This is what keeps the copy honest.
    from onigiri import keys

    for good in ("INBOX", "VOICE2", "abc"):
        assert config._PROJECT_RE.match(good)
        assert keys._KEY_RE.match(f"{good}-1")
    for bad in ("voice-memos", "in_box", "voice memos"):
        assert not config._PROJECT_RE.match(bad)
        assert not keys._KEY_RE.match(f"{bad}-1")


def test_the_record_command_hides_ffmpegs_banner() -> None:
    # Without -hide_banner, ffmpeg's build configuration fills the 400 chars
    # run_cmd keeps of stderr, so the actual cause — "no audio device", the
    # unglamorous reality of a missing Microphone grant — never surfaces.
    assert "-hide_banner" in config.DEFAULT_RECORD


def test_the_record_command_lets_ffmpeg_read_the_terminal() -> None:
    # -nostdin makes ffmpeg ignore the keyboard, so `q` — the documented way
    # to stop a recording — did nothing at all.
    assert "-nostdin" not in config.DEFAULT_RECORD
