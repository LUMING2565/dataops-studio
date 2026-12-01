import io
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from dataops import db
from dataops.models import Dataset
from dataops.services import import_dataset, MAX_UPLOAD_BYTES, MAX_IMPORT_ROWS


def test_public_sessions_are_isolated_resumable_and_tokens_cannot_be_chosen(monkeypatch):
    monkeypatch.setattr(db, '_public_sessions', {})
    forged = 'a' * 43
    token, first = db._public_engine(forged, now=0)
    assert token != forged
    with Session(first) as session:
        session.add(Dataset(dataset_id='private', name='one'))
        session.commit()
    same_token, same_engine = db._public_engine(token, now=1)
    assert same_token == token and same_engine is first
    _, second = db._public_engine(None, now=2)
    with Session(second) as session:
        assert session.scalar(select(Dataset)) is None
    new_token, _ = db._public_engine(token, now=db.SESSION_TTL_SECONDS + 3)
    assert new_token != token


def test_session_capacity_does_not_evict_live_sessions(monkeypatch):
    monkeypatch.setattr(db, '_public_sessions', {})
    monkeypatch.setattr(db, 'MAX_PUBLIC_SESSIONS', 1)
    token, engine = db._public_engine(None, now=0)
    with pytest.raises(RuntimeError, match='会话已满'):
        db._public_engine(None, now=1)
    assert db._public_engine(token, now=1)[1] is engine


def test_upload_limits_rejected_before_parsing():
    with pytest.raises(ValueError, match='10 MB'):
        import_dataset(None, 'test', 'x.csv', b'x' * (MAX_UPLOAD_BYTES + 1))
    content = b'sample_id,data_type,category,source,batch\n' + b'1,a,b,c,d\n' * (MAX_IMPORT_ROWS + 1)
    with pytest.raises(ValueError, match='10000'):
        import_dataset(None, 'test', 'x.csv', content)
