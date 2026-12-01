from collections import Counter

import pytest
from sqlalchemy import create_engine, select, event
from sqlalchemy.orm import Session

from dataops.demo import seed_demo
from dataops.models import Base, Dataset, Sample, Task, Annotator, Inspection, Rework, ReworkEvent


@pytest.fixture
def session():
    engine = create_engine('sqlite:///:memory:')
    @event.listens_for(engine, 'connect')
    def fk(conn, _):
        conn.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        yield s
    engine.dispose()


def test_demo_is_idempotent_and_has_referentially_valid_history(session):
    assert seed_demo(session) is True
    assert seed_demo(session) is False
    assert len(session.scalars(select(Annotator)).all()) == 10
    assert len(session.scalars(select(Task)).all()) == 10
    samples = session.scalars(select(Sample)).all()
    assert len(samples) == 200
    assert len({x.batch for x in samples}) == 5
    assert all(x.source == 'Demo 合成示例' for x in samples)
    failures = session.scalars(select(Inspection).where(Inspection.result == '不合格')).all()
    reworks = session.scalars(select(Rework)).all()
    assert failures and len(reworks) == len(failures)
    events = session.scalars(select(ReworkEvent)).all()
    counts = Counter(event.rework_id for event in events)
    assert all(counts[r.id] >= 1 for r in reworks)
    assert session.scalar(select(Dataset)).is_demo


def test_demo_rejects_collision_without_overwriting(session):
    session.add(Annotator(annotator_id='DEMO-A01', name='真实人员', is_demo=False))
    session.commit()
    with pytest.raises(ValueError, match='ID 已被占用'):
        seed_demo(session)
    assert session.scalar(select(Dataset)) is None
    assert session.scalar(select(Annotator)).name == '真实人员'
