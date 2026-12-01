import pytest
from sqlalchemy import create_engine, select, event
from sqlalchemy.orm import Session

from dataops.models import Base, Dataset, Sample, Inspection, Rework, ReworkEvent, DeliveryItem
from dataops.services import (ensure_error_types, import_dataset, sample_for_inspection,
                              record_inspection, advance_rework, create_delivery, metrics)


@pytest.fixture
def db():
    engine = create_engine('sqlite:///:memory:')
    @event.listens_for(engine, 'connect')
    def fk(conn, _):
        conn.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        ensure_error_types(s)
        s.commit()
        yield s
    engine.dispose()


def test_import_validates_before_writing(db):
    content = ('sample_id,data_type,category,source,batch\n'
               's1,语音,A,Demo,b1\n'
               's1,语音,A,Demo,b1\n').encode()
    with pytest.raises(ValueError, match='重复'):
        import_dataset(db, 'bad', 'bad.csv', content)
    assert db.scalar(select(Dataset)) is None
    assert db.scalar(select(Sample)) is None


def test_inspection_rework_delivery_and_metrics(db):
    content = ('sample_id,data_type,category,source,batch,status\n'
               's1,语音,A,Demo,b1,已完成\n'
               's2,语音,B,Demo,b1,已完成\n').encode()
    import_dataset(db, 'demo', 'sample.csv', content, is_demo=True)
    samples = sorted(sample_for_inspection(db, 2, '分层抽样'), key=lambda x: x.sample_id)
    assert {x.category for x in samples} == {'A', 'B'}
    record_inspection(db, samples[0].id, '不合格', '转写错误', reviewer='质检')
    record_inspection(db, samples[1].id, '合格', reviewer='质检')
    r = db.scalar(select(Rework))
    with pytest.raises(ValueError, match='状态转换'):
        advance_rework(db, r.id, '已验收')
    advance_rework(db, r.id, '待返工', reason='标注错误', operator='负责人')
    advance_rework(db, r.id, '待复检', operator='标注员')
    record_inspection(db, samples[0].id, '合格', reviewer='质检')
    assert samples[0].quality_status == '待验收'
    advance_rework(db, r.id, '已验收', operator='负责人')
    m = metrics(db)
    assert m['quality_rate'] == {'numerator': 2, 'denominator': 2, 'value': 1.0}
    assert m['first_pass_rate']['numerator'] == 1
    assert m['first_pass_rate']['denominator'] == 2
    assert m['rework_rate']['value'] == 0.5
    events = db.scalars(select(ReworkEvent).order_by(ReworkEvent.id)).all()
    assert [e.to_status for e in events] == ['待归因', '待返工', '待复检', '待验收', '已验收']
    delivery = create_delivery(db, 'b1')
    assert delivery.count == 2
    assert len(db.scalars(select(DeliveryItem)).all()) == 2
    with pytest.raises(ValueError, match='没有可交付'):
        create_delivery(db, 'b1')
    db.commit()


def test_jsonl_missing_optional_values_and_partial_dataset_id(db):
    import json
    rows = [
        {'dataset_id': 'jsonl-ds', 'sample_id': 'j1', 'data_type': '语音', 'category': 'A',
         'source': 'Demo', 'batch': 'b-json', 'content': '示例', 'annotator_id': 'ann'},
        {'sample_id': 'j2', 'data_type': '语音', 'category': 'B', 'source': 'Demo',
         'batch': 'b-json', 'content': None, 'task_id': None},
    ]
    data = '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows).encode('utf-8')
    ds = import_dataset(db, 'JSONL 数据', 'data.jsonl', data)
    records = db.scalars(select(Sample).order_by(Sample.sample_id)).all()
    assert ds.dataset_id == 'jsonl-ds'
    assert [x.dataset_id for x in records] == ['jsonl-ds', 'jsonl-ds']
    assert records[0].content == '示例'
    assert records[1].content == '' and records[1].task_id == '' and records[1].annotator_id == ''
    assert all(x.quality_status == '待质检' for x in records)


def test_xlsx_import(db):
    import io
    import pandas as pd
    buffer = io.BytesIO()
    pd.DataFrame([{'sample_id': 'x1', 'data_type': '文本', 'category': 'A',
                   'source': 'Demo', 'batch': 'b-x', 'custom_field': '保留'}]).to_excel(buffer, index=False)
    ds = import_dataset(db, 'Excel 数据', 'data.xlsx', buffer.getvalue())
    sample = db.scalar(select(Sample))
    assert sample.dataset_id == ds.dataset_id
    assert sample.sample_id == 'x1'
    assert '保留' in sample.extra_json


def test_import_rejects_delivered_state_without_writes(db):
    csv = ('sample_id,data_type,category,source,batch,status\n'
           's1,语音,A,Demo,b1,已完成\n'
           's2,语音,A,Demo,b1,已交付\n').encode('utf-8')
    with pytest.raises(ValueError, match='不能直接标记为已交付'):
        import_dataset(db, 'invalid', 'data.csv', csv)
    assert db.scalar(select(Dataset)) is None
    assert db.scalar(select(Sample)) is None


def test_data_persists_after_sqlite_engine_reopened(tmp_path):
    path = tmp_path / 'persist.sqlite'
    url = f'sqlite:///{path.as_posix()}'
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        content = ('sample_id,data_type,category,source,batch\n'
                   'persist-1,语音,A,Demo,b1\n').encode('utf-8')
        ds = import_dataset(session, '持久化', 'data.csv', content)
        dataset_id = ds.dataset_id
        session.commit()
    engine.dispose()
    reopened = create_engine(url)
    with Session(reopened) as session:
        sample = session.scalar(select(Sample))
        assert sample.dataset_id == dataset_id
        assert sample.sample_id == 'persist-1'
        assert sample.status == '待标注'
    reopened.dispose()
