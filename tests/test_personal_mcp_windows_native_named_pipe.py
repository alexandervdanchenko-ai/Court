"""Explicit bounded native local named pipe and ONLY own disposable children."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

import pytest

from native_windows_mcp_identity_child import alive_facts,exited_same_handle,FixtureError
from native_windows_mcp_named_pipe import PREFIX,server,_UNSETTLED

pytestmark=pytest.mark.skipif(sys.platform!="win32" or os.environ.get("COURTMON_NATIVE_MCP_NAMED_PIPE_FIXTURE")!="1",
                             reason="explicit isolated Windows named pipe fixture only")


def check(ok,label):
    if not ok:pytest.fail(label,pytrace=False)


def spawn(tmp_path):
    base=Path(sys._base_executable).resolve(strict=True)
    child=Path(__file__).with_name("native_windows_mcp_named_pipe.py").resolve(strict=True)
    check(base.is_file() and child.is_file(),"fixture executable/script missing")
    return subprocess.Popen([str(base),"-I","-B",str(child)],executable=str(base),cwd=tmp_path,
                            stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                            shell=False,close_fds=True,creationflags=subprocess.CREATE_NO_WINDOW)


def natural_wait(proc):
    try:return proc.wait(timeout=12)
    except subprocess.TimeoutExpired:
        pytest.fail("Disposable local pipe child did not exit naturally; no force attempted",pytrace=False)


@pytest.mark.parametrize("match",[True,False])
def test_secure_random_pipe_exact_own_child_and_challenge(tmp_path,match):
    # Endpoint security/readback is mandatory before creating any child.
    name=PREFIX+secrets.token_hex(16)
    pipe=server(name)
    proc=None
    try:
        proc=spawn(tmp_path)
        handle=int(proc._handle)
        facts=alive_facts(handle)
        check(facts.pid==proc.pid and facts.birth>0,"own child handle identity mismatch")
        # Give only this random local fixture endpoint to the own child, over
        # its existing anonymous stdin. The name is never printed.
        proc.stdin.write((json.dumps({"name":name})+"\n").encode("ascii"));proc.stdin.flush()
        proc.stdin.close()
        deadline=time.monotonic()+5
        pipe.connect(deadline)
        pipe.exact_child(facts)
        check(alive_facts(handle)==facts,"own child identity changed at connection")
        nonce=secrets.token_bytes(32)
        expected=facts.proof(nonce) if match else bytes(32)
        pipe.write_exact(nonce+expected,deadline)
        result=pipe.read_exact(1,deadline)
        check(result==(b"1" if match else b"0"),"connection-bound equality result mismatch")
        pipe.exact_child(facts)
        check(alive_facts(handle)==facts,"own child identity changed after response")
        pipe.write_exact(b"X",deadline)
        check(natural_wait(proc)==(0 if match else 1),"own named-pipe child exit mismatch")
        check(exited_same_handle(handle,facts),"retained exited child identity mismatch")
        check(not pipe.quarantined and not _UNSETTLED,"own pipe cleanup not proved")
    finally:
        try:pipe.close()
        finally:
            if proc is not None:
                if not proc.stdin.closed:proc.stdin.close()
                if proc.poll() is None:natural_wait(proc)


def test_no_client_connect_timeout_terminal_cancellation():
    pipe=server(PREFIX+secrets.token_hex(16))
    try:
        with pytest.raises(FixtureError,match="deadline or wait failure"):
            pipe.connect(time.monotonic()+0.2)
        check(not pipe.quarantined and not _UNSETTLED,"own connect cancellation not proved terminal")
    finally:pipe.close()
