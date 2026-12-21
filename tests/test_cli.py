"""The commands `helixio-connect` offers."""

import pytest

from helixio_connect.__main__ import main


def test_help_lists_the_mapping_and_server_commands_only(capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["--help"])
    assert stopped.value.code == 0
    usage = capsys.readouterr().out
    assert "{explain,check-api}" in usage
    assert "recording" not in usage


@pytest.mark.parametrize("command", ["list", "record", "merge"])
def test_a_recording_file_command_is_a_usage_error_and_reads_nothing(command, tmp_path, capsys):
    path = tmp_path / "bbg.pkl"
    with pytest.raises(SystemExit) as stopped:
        main([command, str(path)])
    assert stopped.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
    assert not path.exists()


def test_explain_prints_where_a_shipped_setting_came_from(capsys):
    assert main(["explain", "USD-SOFR-OIS:5Y"]) == 0
    assert "curves/ois.toml" in capsys.readouterr().out
