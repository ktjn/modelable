"""CLI output survives a stream that cannot encode the source's characters.

Found by running `modelable migrate --preview` against the Observable consumer
workspace with output redirected to a file: its `.mdl` comments contain `→`, the
preview prints each conversion's source diff verbatim, and on Windows a
redirected stream defaults to cp1252. Rich's writer raised `UnicodeEncodeError`
and the command aborted after printing part of its output -- which is exactly
the command a consumer runs to capture migration evidence.

A workspace's own text is untrusted input as far as the console is concerned.
Characters the stream cannot represent are escaped rather than fatal, so the
output stays readable and the command still reports its result. The fix is on
the shared console, so every command that echoes a workspace's text -- the
conversion diffs here, `compact-version --dry-run`, `extract-enum --dry-run` --
is covered by it rather than each one guarding separately.
"""

from pathlib import Path

from click.testing import CliRunner

from modelable.cli import cli

_SOURCE = """domain tracing {
  owner: "tracing-team"

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    // duration → nanoseconds, encoded as a JSON string for 64-bit safety.
    @wire(json: "string")
    durationNanos: int
  }
}
"""


def _workspace(root: Path) -> Path:
    (root / "tracing.mdl").write_text(_SOURCE, encoding="utf-8")
    return root


def test_preview_survives_a_cp1252_stream(tmp_path: Path) -> None:
    _workspace(tmp_path)

    result = CliRunner(charset="cp1252").invoke(cli, ["migrate", str(tmp_path), "--preview"])

    assert result.exception is None, result.exception
    assert result.exit_code == 0, result.output
    assert "ready" in result.output


def test_an_unencodable_character_is_escaped_not_dropped(tmp_path: Path) -> None:
    """Escaped rather than replaced: a silently dropped character in a printed
    diff would misrepresent the source it claims to show."""
    _workspace(tmp_path)

    result = CliRunner(charset="cp1252").invoke(cli, ["migrate", str(tmp_path), "--preview"])

    assert "\\u2192" in result.output or "→" in result.output


def test_a_utf8_stream_prints_the_character_itself(tmp_path: Path) -> None:
    _workspace(tmp_path)

    result = CliRunner(charset="utf-8").invoke(cli, ["migrate", str(tmp_path), "--preview"])

    assert result.exception is None, result.exception
    assert "→" in result.output
