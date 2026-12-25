"""Explicit bounded native acceptance for ONLY an own new disposable child."""
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time

import pytest

from native_windows_mcp_identity_child import alive_facts,exited_same_handle

pytestmark=pytest.mark.skipif(sys.platform!="win32" or os.environ.get("COURTMON_NATIVE_MCP_CHILD_FIXTURE")!="1",
                             reason="explicit isolated Windows child fixture only")


def check(ok,message):
    # Avoid pytest introspection of any PID/token/identifier values.
    if not ok:pytest.fail(message,pytrace=False)


def spawn(tmp_path):
    base=Path(sys._base_executable).resolve(strict=True)
    child=Path(__file__).with_name("native_windows_mcp_identity_child.py").resolve(strict=True)
    check(base.is_file() and child.is_file(),"fixture executable/script missing")
    # Use base interpreter rather than a venv redirector that may launch a
    # different process than the retained CreateProcess handle.
    return subprocess.Popen([str(base),"-I","-B",str(child)],executable=str(base),cwd=tmp_path,
                            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                            shell=False,close_fds=True,creationflags=subprocess.CREATE_NO_WINDOW)


def natural_wait(proc,timeout=12):
    try:return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pytest.fail("Disposable fixture did not exit naturally; no force attempted",pytrace=False)


def cleanup(proc):
    if proc.stdin is not None and not proc.stdin.closed:
        proc.stdin.close()
    if proc.poll() is None:natural_wait(proc)
    if proc.stdout is not None:proc.stdout.close()


@pytest.mark.parametrize("match",[True,False])
def test_retained_own_child_handle_and_same_process_observation(tmp_path,match):
    proc=spawn(tmp_path)
    try:
        handle=int(proc._handle)  # test-only retained Windows CreateProcess handle
        facts=alive_facts(handle)
        check(facts.pid==proc.pid and facts.birth>0,"retained process identity mismatch")
        nonce=secrets.token_bytes(32)
        expected=facts.proof(nonce) if match else bytes(32)
        # Challenge digest only on this private anonymous stdio pipe.
        payload=(json.dumps({"nonce":nonce.hex(),"expected":expected.hex()})+"\n").encode()
        proc.stdin.write(payload);proc.stdin.flush()
        result=queue.Queue(maxsize=1)
        def read():
            try:result.put(proc.stdout.readline(4096))
            except Exception:result.put(None)
        reader=threading.Thread(target=read,daemon=True);reader.start()
        try:wire=result.get(timeout=5)
        except queue.Empty:pytest.fail("Fixture response timed out; no force attempted",pytrace=False)
        check(type(wire) is bytes and wire in (b'{"same": true}\n',b'{"same": false}\n'),
              "unexpected disposable response")
        check(json.loads(wire).get("same") is match,"same-process equality result mismatch")
        # Confirm same retained live handle before normal child exit.
        current=alive_facts(handle)
        check(current==facts,"retained process changed before child exit")
        proc.stdin.write(b"exit\n");proc.stdin.flush()
        check(natural_wait(proc)==(0 if match else 1),"fixture exit status mismatch")
        reader.join(timeout=1)
        check(not reader.is_alive(),"fixture response reader not closed")
        check(exited_same_handle(handle,facts),"retained exited process identity mismatch")
    finally:cleanup(proc)


def test_child_self_timeout_no_parent_command_natural_exit(tmp_path):
    proc=spawn(tmp_path)
    try:
        handle=int(proc._handle);facts=alive_facts(handle)
        check(facts.pid==proc.pid,"owned child handle mismatch")
        # Keep anonymous stdin open but send no command. Child owns its
        # bounded deadline and exits normally without a parent force signal.
        started=time.monotonic()
        check(natural_wait(proc)==0,"self-timeout did not exit normally")
        elapsed=time.monotonic()-started
        check(elapsed<=12,"fixture self-timeout exceeded bound")
        check(exited_same_handle(handle,facts),"retained timeout-exit identity mismatch")
    finally:cleanup(proc)
