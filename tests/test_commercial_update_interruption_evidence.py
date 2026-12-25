"""Known unresolved crash states; evidence only, not a recovery implementation."""
from contextlib import contextmanager
import pytest
from courtmon import commercial_install as install, layout
from test_commercial_install import initial, key, staged, ok


class InjectedPowerLoss(BaseException):
    """No child process, kill, or native launcher: only a metadata boundary."""


@pytest.mark.parametrize("operation,boundary",[
    ("activate",layout.PREVIOUS),("activate",layout.POINTER),
    ("rollback",layout.REJECTED),("rollback",layout.PREVIOUS),
    ("rollback",layout.POINTER),
])
def test_known_interrupted_metadata_state(tmp_path,key,initial,monkeypatch,operation,boundary):
    root,old=initial
    first,v42=staged(tmp_path,key,42,package_only=True)
    second,v43=staged(tmp_path,key,43,package_only=True)
    install.activate(first,root,old,41,[ok])
    if operation=="rollback":
        install.activate(second,root,v42,42,[ok])
    sentinel=root.parent/"CourtMonitor"/"sentinel"
    launch=(root/layout.LAUNCHER_NAME).read_bytes()
    original_atomic=install._atomic_text
    original_locked=install._locked

    @contextmanager
    def abrupt_lock_model(path):
        # Model only the on-disk empty lock left by sudden process loss. This
        # does NOT pretend that a Python exception is actual power loss.
        marker=path/install.LOCK
        with marker.open("xb"):
            pass
        try:
            yield
        except InjectedPowerLoss:
            raise
        else:
            marker.unlink()

    def after_write(path,name,value):
        original_atomic(path,name,value)
        if name==boundary:
            raise InjectedPowerLoss()

    with monkeypatch.context() as m:
        m.setattr(install,"_locked",abrupt_lock_model)
        m.setattr(install,"_atomic_text",after_write)
        with pytest.raises(InjectedPowerLoss):
            if operation=="rollback":
                install.rollback(root,[ok],expected=(v43,v42))
            else:
                install.activate(second,root,v42,42,[ok])

    expected={
        ("activate",layout.PREVIOUS):(v42,v42,set()),
        ("activate",layout.POINTER):(v43,v42,set()),
        ("rollback",layout.REJECTED):(v43,v42,{v43}),
        ("rollback",layout.PREVIOUS):(v43,v43,{v43}),
        ("rollback",layout.POINTER):(v42,v43,{v43}),
    }[(operation,boundary)]
    assert (layout.read_pointer(root),layout.read_pointer(root,layout.PREVIOUS),install._rejected(root))==expected
    assert (root/install.LOCK).read_bytes()==b""
    assert install._locked is original_locked
    with pytest.raises(install.InstallError):
        install.verify_active_history(root)
    assert (root/install.LOCK).exists()  # no stale lock deletion
    assert install._history(root,v42).vid==v42
    assert install._history(root,v43).vid==v43
    assert (root/layout.LAUNCHER_NAME).read_bytes()==launch
    assert sentinel.read_text()=="unchanged"


def test_known_restoration_failure_unlocks_ambiguous_metadata(tmp_path,key,initial,monkeypatch):
    root,old=initial
    first,v42=staged(tmp_path,key,42)
    second,v43=staged(tmp_path,key,43)
    install.activate(first,root,old,41,[ok])
    install.activate(second,root,v42,42,[ok])
    original=install._atomic_text
    count=0
    def failing(path,name,value):
        nonlocal count
        if name==layout.PREVIOUS:
            count+=1
            if count==2:
                raise OSError("synthetic restoration failure")
        if name==layout.POINTER:
            raise OSError("synthetic commit failure")
        return original(path,name,value)
    monkeypatch.setattr(install,"_atomic_text",failing)
    with pytest.raises(OSError,match="synthetic commit failure"):
        install.rollback(root,[ok],expected=(v43,v42))
    assert layout.read_pointer(root)==layout.read_pointer(root,layout.PREVIOUS)==v43
    assert v43 not in install._rejected(root)
    assert not (root/install.LOCK).exists()  # known unsafe ambiguity, not success
    assert install.verify_active_history(root)==v43  # current check misses previous ambiguity
