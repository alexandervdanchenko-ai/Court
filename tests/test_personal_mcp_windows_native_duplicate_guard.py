"""Explicit no-child max2 diagnostic; never opens client or starts process."""
import os
import secrets
import sys
import pytest
from native_windows_mcp_named_pipe import PREFIX,probe_first_instance_max2,_UNSETTLED

pytestmark=pytest.mark.skipif(sys.platform!="win32" or os.environ.get("COURTMON_NATIVE_MCP_DUPLICATE_GUARD_FIXTURE")!="1",
                             reason="explicit isolated Windows duplicate guard diagnostic only")


def test_first_instance_guard_separate_max2_no_child():
    probe_first_instance_max2(PREFIX+secrets.token_hex(16))
    assert not _UNSETTLED
