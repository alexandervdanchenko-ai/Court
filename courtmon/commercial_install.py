"""Atomic activation of a verified commercial archive; no legacy launcher replacement."""
import hashlib
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import commercial_package as package, layout, product_scope as scope, signed_updates as signed

HISTORY="trusted-packages"
LOCK=".commercial-update.lock"


class InstallError(ValueError):
    pass


def _ordinary(path, directory=False):
    if package._reparse(path) or not (path.is_dir() if directory else path.is_file()):
        raise InstallError("Недопустимый путь коммерческой установки.")


def _root(root):
    root=Path(root)
    if not scope.commercial() or not scope.is_own_root(root):
        raise InstallError("Нужна отдельная коммерческая раскладка.")
    _ordinary(root,True)
    _ordinary(root/layout.VERSIONS,True)
    _ordinary(root/layout.LAUNCHER_NAME)
    for name in (layout.POINTER,layout.PREVIOUS,layout.REJECTED,HISTORY):
        path=root/name
        if package._reparse(path):
            raise InstallError("В установке обнаружена ссылка.")
    history=root/HISTORY
    history.mkdir(exist_ok=True)
    _ordinary(history,True)
    return root


@contextmanager
def _locked(root):
    path=root/LOCK
    try:
        fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except OSError:
        raise InstallError("Установка уже выполняется или требует проверки после сбоя.") from None
    try:
        os.close(fd)
        yield
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _read_raw(path):
    _ordinary(path)
    with path.open("rb") as f:
        return f.read(signed.MAX_MANIFEST+1)


def _copy_verified(src,dst,asset):
    _ordinary(src)
    digest=hashlib.sha256()
    size=0
    with src.open("rb") as f,dst.open("xb") as out:
        for block in iter(lambda:f.read(1024*1024),b""):
            size+=len(block)
            if size>asset["size"]:
                raise InstallError("Размер пакета изменился.")
            digest.update(block)
            out.write(block)
        out.flush()
        os.fsync(out.fileno())
    if (size,digest.hexdigest())!=(asset["size"],asset["sha256"]):
        raise InstallError("Размер или хеш пакета изменились.")


def _atomic_text(root,name,text):
    if package._reparse(root/name):
        raise InstallError("В установке обнаружена ссылка.")
    fd,tmp=tempfile.mkstemp(prefix=".pointer-",dir=root)
    try:
        with os.fdopen(fd,"wb") as file:
            file.write(text.encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp,root/name)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _rejected(root):
    path=root/layout.REJECTED
    if not path.exists():
        return set()
    _ordinary(path)
    with path.open("r",encoding="utf-8") as file:
        raw=file.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise InstallError("Журнал отменённых версий слишком велик.")
    entries={line.strip() for line in raw.splitlines() if line.strip()}
    if not all(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-b[0-9]+",v) for v in entries):
        raise InstallError("Журнал отменённых версий повреждён.")
    return entries


def _switch(root,old,new):
    if layout.read_pointer(root)!=old:
        raise InstallError("Активная версия уже изменилась.")
    _ordinary(root/layout.LAUNCHER_NAME)
    previous = layout.read_pointer(root,layout.PREVIOUS)
    _atomic_text(root,layout.PREVIOUS,layout.pointer_text(old)+"\r\n")
    try:
        _atomic_text(root,layout.POINTER,layout.pointer_text(new)+"\r\n")
    except (OSError,InstallError):
        # If pointer wasn't published, restore the previous metadata. A crash
        # can still interrupt both writes; never infer a new active version.
        if layout.read_pointer(root)==old:
            try:
                if previous:
                    _atomic_text(root,layout.PREVIOUS,layout.pointer_text(previous)+"\r\n")
                else:
                    (root/layout.PREVIOUS).unlink(missing_ok=True)
            except OSError:
                pass
        raise


def _checks(directory,verified,checks):
    if not checks:
        raise InstallError("Не настроены обязательные проверки данных перед переходом.")
    for check in checks:
        if check(directory,verified.manifest):
            raise InstallError("Не выполнена проверка совместимости или резервного копирования.")


def _history(root,vid):
    folder=root/HISTORY/vid
    _ordinary(folder,True)
    raw=_read_raw(folder/"manifest.json")
    verified=package._verify_protected_history_archive(folder/"package.zip",raw)
    if verified.vid!=vid:
        raise InstallError("Архив истории предназначен для другой версии.")
    return verified


def _confirm_target(root,directory,verified):
    # Backup and compatibility checks may take time. Reopen the exact history
    # used by verify_active_history before changing any selection metadata.
    saved=_history(root,verified.vid)
    if saved!=verified:
        raise InstallError("Сохранённая сборка изменилась во время проверки.")
    package.verify_installed(directory,saved)


def _require_blank_v3_profile(root,vid,*,preserved=False):
    """First V3 setup does not authorize importing/overwriting a working profile."""
    from . import paths
    marker=root/"home.txt"
    if marker.exists() or package._reparse(marker) or os.environ.get(scope.home_env()):
        raise InstallError("Перенос рабочей папки требует отдельного подтверждения.")
    profile=paths.validate_commercial_home(paths.documents_dir()/scope.documents_folder())
    if package._reparse(profile) or (profile.exists() and (
            not profile.is_dir() or any(profile.iterdir()))):
        raise InstallError("Рабочая папка не пуста. Данные не изменены.")
    history_name=vid if preserved else ".setup-"+vid
    if ({p.name for p in (root/layout.VERSIONS).iterdir()}!={vid}
            or {p.name for p in (root/HISTORY).iterdir()}!={history_name}):
        raise InstallError("Найдены другие версии или история. Данные не изменены.")


def _publish_first_pointer_v3(root,vid):
    """Exclusive first pointer; never replace any existing pointer."""
    fd,temp=tempfile.mkstemp(prefix=".first-pointer-",dir=root)
    path=Path(temp)
    try:
        with os.fdopen(fd,"wb") as file:
            file.write((layout.pointer_text(vid)+"\r\n").encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
        os.link(path,root/layout.POINTER)
    finally:
        path.unlink(missing_ok=True)


def seed_initial(root,vid,expected_build):
    """Initial Authenticode-trusted setup only; archive signed by the update key.

    An installer is a distribution artifact, so the signed historical manifest
    may have expired. It must match every newly installed file and the exact
    version/build of the executable performing this check. Existing installs
    are never imported or overwritten by this entry point.
    """
    stream=signed.expected_stream_config()
    if (not layout.valid_vid(vid) or not vid.endswith(f"-b{expected_build}")
            or (stream is not None and (type(expected_build) is not int
                                        or not 1<=expected_build<=2**31-1))):
        raise InstallError("Недопустимый идентификатор первой сборки.")
    root=_root(root)
    with _locked(root):
        if any((root/name).exists() or package._reparse(root/name)
               for name in (layout.POINTER,layout.PREVIOUS,layout.REJECTED)):
            raise InstallError("Повторная установка поверх активной версии запрещена.")
        directory=root/layout.VERSIONS/vid
        _ordinary(directory,True)
        staging=root/HISTORY/(".setup-"+vid)
        record=root/HISTORY/vid
        _ordinary(staging,True)
        if record.exists() or package._reparse(record):
            raise InstallError("История первой сборки уже существует.")
        if {p.name for p in staging.iterdir()}!={"package.zip","manifest.json"}:
            raise InstallError("Неполная история первой сборки.")
        if stream is not None:
            _require_blank_v3_profile(root,vid)
        raw=_read_raw(staging/"manifest.json")
        verified=package.verify_archive(staging/"package.zip",raw,0,historical=stream is None)
        if verified.vid!=vid or verified.build!=expected_build:
            raise InstallError("Подписанный архив не соответствует первой сборке.")
        package.verify_installed(directory,verified)
        with (root/layout.LAUNCHER_NAME).open("rb") as f:
            if package._hash_stream(f,verified.manifest["files"][layout.LAUNCHER_IN_VERSION][0])!=tuple(
                    verified.manifest["files"][layout.LAUNCHER_IN_VERSION]):
                raise InstallError("Постоянный запускатель не соответствует подписанному архиву.")
        os.replace(staging,record)
        # Recheck the preserved record, then publish the first pointer last.
        if stream is None:
            saved=_history(root,vid)
        else:
            preserved_raw=_read_raw(record/"manifest.json")
            if preserved_raw!=raw:
                raise InstallError("Манифест первой сборки изменился.")
            saved=package.verify_archive(record/"package.zip",preserved_raw,0)
            if saved.vid!=vid or saved.build!=expected_build:
                raise InstallError("Архив первой сборки изменился.")
            _require_blank_v3_profile(root,vid,preserved=True)
        package.verify_installed(directory,saved)
        if (root/layout.POINTER).exists() or package._reparse(root/layout.POINTER):
            raise InstallError("Активная версия появилась во время установки.")
        if stream is None:
            _atomic_text(root,layout.POINTER,layout.pointer_text(vid)+"\r\n")
        else:
            with (root/layout.LAUNCHER_NAME).open("rb") as f:
                if package._hash_stream(f,saved.manifest["files"][layout.LAUNCHER_IN_VERSION][0])!=tuple(
                        saved.manifest["files"][layout.LAUNCHER_IN_VERSION]):
                    raise InstallError("Постоянный запускатель изменился.")
            # Installed/launcher checks can take time. Revalidate the exact preserved
            # envelope and archive, then check profile and expiry again just before
            # the exclusive pointer operation.
            _ordinary(record,True)
            record_manifest=record/"manifest.json"
            record_package=record/"package.zip"
            final_raw=_read_raw(record_manifest)
            if final_raw!=raw:
                raise InstallError("Манифест первой сборки изменился.")
            payload=signed.verify_fresh_manifest(final_raw,0)
            if payload["build"]!=expected_build or layout.vid_for(payload["version"],payload["build"])!=vid:
                raise InstallError("Архив первой сборки изменился.")
            _ordinary(record_package)
            before=record_package.stat()
            with record_package.open("rb") as file:
                package._archive_digest(file,payload["assets"]["package"])
            _require_blank_v3_profile(root,vid,preserved=True)
            _ordinary(record,True)
            _ordinary(record_package)
            after=record_package.stat()
            identity=lambda st:(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
            if identity(before)!=identity(after) or _read_raw(record_manifest)!=final_raw:
                raise InstallError("Сохранённая история первой сборки изменилась.")
            if any((root/name).exists() or package._reparse(root/name)
                   for name in (layout.POINTER,layout.PREVIOUS,layout.REJECTED)):
                raise InstallError("История появилась во время установки.")
            signed.verify_fresh_manifest(final_raw,0)
            _publish_first_pointer_v3(root,vid)
        return vid


def activate(staged,root,current_vid,current_build,checks):
    """Fresh signed package, exclusive lock; current changes last. Stable launcher unchanged."""
    root=_root(root)
    staged=Path(staged)
    if staged.suffix!=".zip" or package._reparse(staged.parent) or staged.resolve().parent!=signed.staging_dir().resolve():
        raise InstallError("Файл находится вне коммерческого staging.")
    # Read and verify the signed envelope; copy to private work folder and verify that copy.
    raw=_read_raw(signed._sidecar(staged))
    payload=signed.verify_fresh_manifest(raw,current_build)
    vid=layout.vid_for(payload["version"],payload["build"])
    with _locked(root):
        if (layout.read_pointer(root)!=current_vid or not layout.valid_vid(current_vid)
                or not current_vid.endswith(f"-b{current_build}")):
            raise InstallError("Текущая версия изменилась.")
        old=root/layout.VERSIONS/current_vid
        _ordinary(old,True)
        old_manifest=layout.load_manifest(old)
        if old_manifest.get("channel")!=signed.CHANNEL or old_manifest.get("build")!=current_build:
            raise InstallError("Текущая версия не относится к коммерческому каналу.")
        if payload["format"]==signed.STREAM_FORMAT:
            prior=_history(root,current_vid)
            if prior.build!=current_build:
                raise InstallError("Архив текущей версии не соответствует установленной сборке.")
            package.verify_installed(old,prior)
        floor=max([current_build]+[int(v.rsplit("-b",1)[1]) for v in _rejected(root)])
        if payload["build"]<=floor:
            raise InstallError("Обновление устарело или ранее отменено.")
        work=Path(tempfile.mkdtemp(prefix=".verify-",dir=root/HISTORY))
        candidate=root/layout.VERSIONS/vid
        record=root/HISTORY/vid
        try:
            zip_path=work/"package.zip"
            _copy_verified(staged,zip_path,payload["assets"]["package"])
            with (work/"manifest.json").open("xb") as envelope:
                envelope.write(raw)
                envelope.flush()
                os.fsync(envelope.fileno())
            extracted=work/"extracted"
            verified=package.verify_archive(zip_path,raw,current_build,extracted)
            if candidate.exists() or package._reparse(candidate):
                package.verify_installed(candidate,verified)
            else:
                os.replace(extracted,candidate)
            if extracted.exists():
                shutil.rmtree(extracted)
            if record.exists() or package._reparse(record):
                past=_history(root,vid)
                if payload["format"]==signed.STREAM_FORMAT and _read_raw(record/"manifest.json")!=raw:
                    raise InstallError("Неизменяемый манифест сохранённой сборки отличается.")
                if (past.manifest!=verified.manifest or past.manifest_hash!=verified.manifest_hash):
                    raise InstallError("Сохранённый архив сборки отличается.")
            else:
                os.replace(work,record)
            # All file checks and a successful database backup precede pointer activation.
            _checks(candidate,verified,checks)
            _confirm_target(root,candidate,verified)
            # Check expiry again immediately before activation.
            signed.verify_fresh_manifest(raw,current_build)
            _switch(root,current_vid,vid)
            return vid
        finally:
            if work.exists():
                shutil.rmtree(work,ignore_errors=True)


def rollback(root,checks,expected=None):
    """Only a previous version with its preserved, vendor-signed package can be selected."""
    root=_root(root)
    with _locked(root):
        cur,prev=layout.read_pointer(root),layout.read_pointer(root,layout.PREVIOUS)
        if expected is not None and (cur,prev)!=tuple(expected):
            raise InstallError("Выбранные версии уже изменились.")
        if not cur or not prev or cur==prev or prev in _rejected(root):
            raise InstallError("Нет разрешённой предыдущей версии.")
        _ordinary(root/layout.VERSIONS/cur,True)
        stream=signed.expected_stream_config()
        if stream is None:
            manifest=layout.load_manifest(root/layout.VERSIONS/cur)
            if manifest.get("channel")!=signed.CHANNEL:
                raise InstallError("Текущая версия не относится к коммерческому каналу.")
        else:
            # The current installed executable/inner manifest may be damaged.
            # The protected signed archive is the authority for rollback order.
            current=_history(root,cur)
        prior=_history(root,prev)
        if stream is not None and prior.build>=current.build:
            raise InstallError("Недопустимый номер предыдущей версии.")
        target=root/layout.VERSIONS/prev
        package.verify_installed(target,prior)
        _checks(target,prior,checks)
        _confirm_target(root,target,prior)
        rejected_before=_rejected(root)
        existed=(root/layout.REJECTED).exists()
        rejected=rejected_before|{cur}
        # Persist rejection first; restore metadata on a failed pointer write.
        _atomic_text(root,layout.REJECTED,"\n".join(sorted(rejected))+"\n")
        try:
            _switch(root,cur,prev)
        except (OSError,InstallError):
            if layout.read_pointer(root)==cur:
                try:
                    if existed:
                        _atomic_text(root,layout.REJECTED,"\n".join(sorted(rejected_before))+("\n" if rejected_before else ""))
                    else:
                        (root/layout.REJECTED).unlink(missing_ok=True)
                except (OSError,InstallError):
                    pass
            raise
        return cur,prev


def verify_active_history(root):
    """Last verification before the updater starts the newly selected version."""
    root=_root(root)
    with _locked(root):
        vid=layout.read_pointer(root)
        if not vid or vid in _rejected(root):
            raise InstallError("Активная версия не подтверждена.")
        verified=_history(root,vid)
        package.verify_installed(root/layout.VERSIONS/vid,verified)
        if layout.read_pointer(root)!=vid:
            raise InstallError("Активная версия изменилась.")
        return vid


def verify_active_identity(root,current_build):
    """Read independently verified installed archive identity under the update lock."""
    root=_root(root)
    with _locked(root):
        vid=layout.read_pointer(root)
        if (not layout.valid_vid(vid) or vid in _rejected(root)
                or type(current_build) is not int or not vid.endswith(f"-b{current_build}")):
            raise InstallError("Активная сборка не подтверждена.")
        folder=root/HISTORY/vid
        _ordinary(folder,True)
        raw=_read_raw(folder/"manifest.json")
        key,url=signed.config()
        envelope=signed._parse(raw)
        try:
            meta=envelope["payload"]
            when=signed._time(meta["issued_at"])
            format_id=meta["format"]
        except (KeyError,TypeError):
            raise InstallError("Некорректный архивный манифест.") from None
        # V1/V2 are permitted only as verified protected installation history.
        stream=signed.expected_stream_config() if format_id==signed.STREAM_FORMAT else None
        if format_id==signed.STREAM_FORMAT and stream is None:
            raise InstallError("Архив истории V3 не соответствует каналу.")
        payload=signed.verify_manifest(raw,key,url,0,now=when,expected_stream=stream)
        verified=package._verify_verified_archive(folder/"package.zip",payload)
        if verified.vid!=vid or verified.build!=current_build:
            raise InstallError("Архив истории предназначен для другой версии.")
        package.verify_installed(root/layout.VERSIONS/vid,verified)
        if layout.read_pointer(root)!=vid:
            raise InstallError("Активная версия изменилась.")
        asset=payload["assets"]["package"]
        return (verified.build,verified.version,asset["size"],asset["sha256"])
