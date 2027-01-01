"""Shared pytest fixtures.

CLI output is pinned to plain text before anything imports `rich`: it honours
`FORCE_COLOR`, many tests match substrings or split tokens out of captured CLI
output, and a `Console` built at import time keeps whatever it saw then. With
`FORCE_COLOR` set -- which CI runners and npm-driven shells do -- 57 tests
failed on escape sequences alone, a property of the environment rather than of
the code under test. `NO_COLOR` wins over `FORCE_COLOR` in rich, and
`TERM=dumb` covers libraries that only consult the terminal type.
"""

import os

os.environ.pop("FORCE_COLOR", None)
os.environ.pop("COLORTERM", None)
os.environ["NO_COLOR"] = "1"
os.environ["TERM"] = "dumb"

from pathlib import Path

import pytest
import pytest_asyncio
from helpers import SERVER_CMD
from lsprotocol import types
from pytest_lsp.client import make_test_lsp_client

import modelable._pydantic_py314_compat  # noqa: F401 — must precede pydantic model imports

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixture_path():
    return FIXTURES


@pytest_asyncio.fixture(scope="module")
async def lsp(request):
    """Start the LSP server and complete the initialize handshake.

    The ``workspace_root`` parameter (a Path) is passed via indirect fixture
    parametrization or the ``lsp_workspace`` pytest mark.
    """
    workspace_root: Path = request.param
    client = make_test_lsp_client()
    await client.start_io(*SERVER_CMD)
    await client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=workspace_root.as_uri(),
            workspace_folders=[types.WorkspaceFolder(uri=workspace_root.as_uri(), name=workspace_root.name)],
        )
    )
    yield client
    await client.shutdown_session()
