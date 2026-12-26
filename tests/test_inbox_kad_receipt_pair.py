"""Synthetic inbox receipt pairs. No court calls or actual documents."""
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from courtmon import inbox,kad

PDF=b"%PDF-1.4\n% synthetic fixture\n%%EOF\n"
URL="https://kad.arbitr.ru/Kad/PdfDocument/synthetic-case/synthetic-act/file.pdf"
IDENT=("synthetic-case","synthetic-act")
PERSONAL=not hasattr(kad,"_receipt_path")


def receipt_path(pdf):
    if PERSONAL:
        from courtmon import kad_receipts
        return kad_receipts.receipt_path(pdf)
    return kad._receipt_path(pdf)


def verify(pdf):
    if PERSONAL:
        from courtmon import kad_receipts
        return kad_receipts.verified(pdf,IDENT,max_size=kad.ACT_MAX)
    receipt=receipt_path(pdf)
    return receipt.exists() and kad._cached_act_or_free(pdf)[0]==pdf


def fixture(tmp_path):
    folder=tmp_path/"case"; folder.mkdir()
    incoming=folder/inbox.inbox_name(); incoming.mkdir()
    act=kad.ArbAct(name="\u0420\u0435\u0448\u0435\u043d\u0438\u0435",date="2026-12-24",url=URL)
    pdf=kad.act_destination(incoming,act); pdf.write_bytes(PDF)
    if PERSONAL:
        from courtmon import kad_receipts
        kad_receipts.write_verified(pdf,IDENT,len(PDF),hashlib.sha256(PDF).hexdigest(),max_size=kad.ACT_MAX)
    else:
        kad._write_receipt(pdf,pdf)
    receipt=receipt_path(pdf); assert verify(pdf)
    conn=sqlite3.connect(":memory:")
    for table in ("acts","arb_acts"):conn.execute("CREATE TABLE "+table+"(saved_path TEXT)")
    conn.execute("INSERT INTO arb_acts VALUES (?)",(str(pdf),));conn.commit()
    return folder,pdf,receipt,SimpleNamespace(conn=conn)


def saved(db):return Path(db.conn.execute("SELECT saved_path FROM arb_acts").fetchone()[0])


def plan(folder):return inbox.plan(folder,read_text=False)


def assert_original(pdf,receipt,original,db):
    assert pdf.read_bytes()==PDF and receipt.read_bytes()==original and saved(db)==pdf


def test_normal_pair_move_and_journal(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    pl=plan(folder); assert len(pl["moves"])==1 and not pl["duplicates"]
    result=inbox.apply_plan(pl,db=db); moved=saved(db)
    assert result["moved"]==1 and result["acts_updated"]==1 and not result["errors"]
    assert moved!=pdf and moved.read_bytes()==PDF and verify(moved)
    assert receipt_path(moved).read_bytes()==original and not pdf.exists() and not receipt.exists()
    for key in ("journal","rollback"):
        text=Path(result[key]).read_text(encoding="utf-8-sig")
        assert receipt.name in text and receipt_path(moved).name in text and moved.name in text


def test_pair_collision_uses_next_free_suffix_and_preserves_receipt(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    target=Path(plan(folder)["moves"][0]["dst"]); target.parent.mkdir()
    target.write_bytes(b"%PDF-1.4\n% unrelated\n%%EOF\n")
    n2=target.with_name(target.stem+" (2)"+target.suffix)
    reserved=receipt_path(n2); reserved.write_bytes(b"unrelated receipt-like file")
    result=inbox.apply_plan(plan(folder),db=db); moved=saved(db)
    assert not result["errors"] and moved.name==target.stem+" (3)"+target.suffix
    assert target.read_bytes()!=PDF and reserved.read_bytes()==b"unrelated receipt-like file"
    assert verify(moved) and receipt_path(moved).read_bytes()==original


def test_partial_move_rolls_back_pair(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    move=inbox._exclusive_move
    def fail(src,dst):
        if Path(src)==receipt:raise OSError("synthetic receipt move failure")
        return move(src,dst)
    with patch.object(inbox,"_exclusive_move",side_effect=fail):result=inbox.apply_plan(plan(folder),db=db)
    assert result["moved"]==0 and result["errors"]
    assert_original(pdf,receipt,original,db); assert verify(pdf)
    assert len(list(folder.rglob("*.pdf")))==1


def test_database_failure_rolls_back_pair_and_record(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    db.conn.execute("CREATE TRIGGER reject_update BEFORE UPDATE ON arb_acts BEGIN SELECT RAISE(ABORT,'synthetic DB failure'); END")
    db.conn.commit()
    result=inbox.apply_plan(plan(folder),db=db)
    assert result["moved"]==0 and result["errors"] and not db.conn.in_transaction
    assert_original(pdf,receipt,original,db); assert verify(pdf)
    assert len(list(folder.rglob("*.pdf")))==1


def test_invalid_or_foreign_receipt_never_moved(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    if not PERSONAL:
        from courtmon import mosgorsud as MG
        MG._set_attrs(receipt,MG._FILE_ATTRIBUTE_NORMAL) # only synthetic fixture
    receipt.write_bytes(b"{invalid}")
    result=inbox.apply_plan(plan(folder),db=db)
    assert result["moved"]==0 and result["errors"]; assert_original(pdf,receipt,b"{invalid}",db)
    receipt.write_bytes(original)
    extra=next(p for p in inbox._receipt_names(pdf) if p!=receipt); extra.write_bytes(b"foreign")
    result=inbox.apply_plan(plan(folder),db=db)
    assert result["moved"]==0 and result["errors"]; assert_original(pdf,receipt,original,db)
    assert extra.read_bytes()==b"foreign"


def test_duplicate_metadata_keeps_receipt_with_original_not_twin(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    target=Path(plan(folder)["moves"][0]["dst"]); target.parent.mkdir(); target.write_bytes(PDF)
    # Twin's separate metadata must never be treated as the moved document's receipt.
    twin_receipt=receipt_path(target); twin_receipt.write_bytes(b"other metadata")
    pl=plan(folder); assert len(pl["duplicates"])==1
    result=inbox.apply_plan(pl,db=db); moved=saved(db)
    assert result["duplicates"]==1 and result["moved"]==0 and not result["errors"]
    assert moved!=target and verify(moved) and receipt_path(moved).read_bytes()==original
    assert target.read_bytes()==PDF and twin_receipt.read_bytes()==b"other metadata"


def test_incompatible_name_and_outside_destination_refused(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    for dst in (folder/"unrelated.pdf",tmp_path/"outside.pdf"):
        pl=plan(folder); pl["moves"][0]["dst"]=str(dst)
        result=inbox.apply_plan(pl,db=db)
        assert result["moved"]==0 and result["errors"] and not dst.exists()
        assert_original(pdf,receipt,original,db)


def test_ordinary_unreceipted_pdf_unchanged_and_sidecar_not_standalone(tmp_path):
    folder=tmp_path/"case"; folder.mkdir(); incoming=folder/inbox.inbox_name(); incoming.mkdir()
    pdf=incoming/"\u0420\u0435\u0448\u0435\u043d\u0438\u0435.pdf"; pdf.write_bytes(PDF)
    technical=receipt_path(incoming/"other.pdf"); technical.write_bytes(b"orphan technical record")
    pl=plan(folder); assert len(pl["moves"])==1 and Path(pl["moves"][0]["src"])==pdf
    result=inbox.apply_plan(pl); assert result["moved"]==1 and not result["errors"] and technical.exists()


def test_ordinary_pdf_cannot_acquire_existing_destination_receipt(tmp_path):
    folder=tmp_path/"case"; folder.mkdir(); incoming=folder/inbox.inbox_name(); incoming.mkdir()
    pdf=incoming/"\u0420\u0435\u0448\u0435\u043d\u0438\u0435.pdf"; pdf.write_bytes(PDF)
    target=Path(plan(folder)["moves"][0]["dst"]); target.parent.mkdir()
    orphan=receipt_path(target); orphan.write_bytes(b"orphan technical record")
    result=inbox.apply_plan(plan(folder)); assert result["moved"]==1 and not result["errors"]
    assert not target.exists() and orphan.read_bytes()==b"orphan technical record"
    new=target.with_name(target.stem+" (2)"+target.suffix)
    assert new.read_bytes()==PDF and not receipt_path(new).exists()


def test_duplicate_json_keys_and_wrong_identity_are_not_admitted(tmp_path):
    folder,pdf,receipt,db=fixture(tmp_path); original=receipt.read_bytes()
    if not PERSONAL:
        from courtmon import mosgorsud as MG
        MG._set_attrs(receipt,MG._FILE_ATTRIBUTE_NORMAL)
    # Duplicate field must fail even when last value equals expected.
    raw=original[:-1]+(b',"version":1}' if PERSONAL else b',"v":1}')
    receipt.write_bytes(raw)
    result=inbox.apply_plan(plan(folder),db=db)
    assert result["moved"]==0 and result["errors"]; assert_original(pdf,receipt,raw,db)
    record=json.loads(original)
    if PERSONAL:record["act"]="different-act"
    else:record["destination"]="unrelated [ffffffffffffffffffff].pdf"
    raw=json.dumps(record).encode("utf-8"); receipt.write_bytes(raw)
    result=inbox.apply_plan(plan(folder),db=db)
    assert result["moved"]==0 and result["errors"]; assert_original(pdf,receipt,raw,db)
