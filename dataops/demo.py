"""Reproducible synthetic data for local demonstrations, never real customer data."""
import random
from datetime import datetime, timedelta

from sqlalchemy import select
from .models import Annotator, Dataset, Inspection, Rework, ReworkEvent, Sample, Task

DEMO_DATASET_ID = 'DEMO-DATASET-001'


def seed_demo(session):
    """Add one deterministic Demo dataset. Return False if it is already present.

    All inserts run in the caller's session, and this function commits atomically.
    Reserved demo IDs are checked to avoid modifying existing non-demo records.
    """
    existing = session.scalar(select(Dataset).where(Dataset.dataset_id == DEMO_DATASET_ID))
    if existing:
        if not existing.is_demo:
            raise ValueError('演示数据集 ID 已被非 Demo 数据占用，未导入。')
        return False
    ann_ids = [f'DEMO-A{i:02d}' for i in range(1, 11)]
    task_ids = [f'DEMO-T{i:02d}' for i in range(1, 11)]
    if (session.scalar(select(Annotator.id).where(Annotator.annotator_id.in_(ann_ids)).limit(1))
            or session.scalar(select(Task.id).where(Task.task_id.in_(task_ids)).limit(1))):
        raise ValueError('演示人员或任务 ID 已被占用，未导入。')
    rng = random.Random(20261201)
    today = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
    session.add(Dataset(dataset_id=DEMO_DATASET_ID, name='Demo · 合成语音数据',
                        filename='synthetic-demo', is_demo=True, created_at=today - timedelta(days=20)))
    rates = [0.95, 0.90, 0.85, 0.80, 0.75, 0.95, 0.70, 0.85, 0.90, 0.80]
    progress = [20, 18, 16, 14, 12, 20, 17, 13, 10, 8]
    errors = ['音频质量错误', '文本与音频不匹配', '转写错误', '时间轴对齐错误', '标签错误', '格式错误', '其他']
    for i in range(10):
        ann = ann_ids[i]
        task = task_ids[i]
        n_done = progress[i]
        session.add(Annotator(annotator_id=ann, name=f'Demo 标注员 {i + 1:02}',
                              cost_per_hour=float(35 + (i % 5) * 5), is_demo=True,
                              created_at=today - timedelta(days=20)))
        session.add(Task(task_id=task, name=f'Demo 标注任务 {i + 1:02}', target=20,
                         annotator_id=ann, due_date=(today + timedelta(days=i - 3)).date(),
                         status='已完成' if n_done == 20 else '进行中',
                         completed_at=today - timedelta(days=1) if n_done == 20 else None,
                         is_demo=True, created_at=today - timedelta(days=19)))
        for j in range(20):
            done = j < n_done
            completed_at = today - timedelta(days=(i * 3 + j) % 14, hours=(j % 6)) if done else None
            sample = Sample(dataset_id=DEMO_DATASET_ID, sample_id=f'DEMO-S{i + 1:02}-{j + 1:03}',
                            data_type='语音', category=['普通话', '方言', '噪声场景'][j % 3],
                            source='Demo 合成示例', batch=f'DEMO-B{i % 5 + 1:02}',
                            status='已完成' if done else '待标注', quality_status='待质检',
                            annotator_id=ann, task_id=task, duration_seconds=float(45 + (i * 17 + j * 11) % 115) if done else 0,
                            content=f'【Demo 合成文本】样本 {i + 1}-{j + 1}', completed_at=completed_at,
                            created_at=today - timedelta(days=19))
            session.add(sample)
            session.flush()
            if not done or j % 5 == 0:
                continue
            passed = rng.random() < rates[i]
            error = '' if passed else errors[(i + j) % len(errors)]
            inspected_at = completed_at + timedelta(hours=1)
            sample.quality_status = '合格' if passed else '不合格'
            inspection = Inspection(sample_pk=sample.id, result='合格' if passed else '不合格',
                                    error_type=error, reviewer='Demo 质检员', stage='初检',
                                    note='Demo 模拟人工质检', created_at=inspected_at)
            session.add(inspection)
            session.flush()
            if not passed:
                rework = Rework(sample_pk=sample.id, inspection_id=inspection.id, error_type=error,
                                assignee=ann, status='待归因', reason='', created_at=inspected_at,
                                updated_at=inspected_at)
                session.add(rework)
                session.flush()
                session.add(ReworkEvent(rework_id=rework.id, from_status='', to_status='待归因',
                                        operator='Demo 质检员', note='Demo 问题发现', created_at=inspected_at))
                if j % 2 == 0:
                    rework.status = '待返工'
                    rework.reason = 'Demo 模拟错误归因'
                    rework.updated_at = inspected_at + timedelta(minutes=10)
                    session.add(ReworkEvent(rework_id=rework.id, from_status='待归因', to_status='待返工',
                                            operator='Demo 负责人', note=rework.reason, created_at=rework.updated_at))
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    return True
