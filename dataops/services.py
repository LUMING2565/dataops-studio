"""Validated application operations. Caller commits or rolls back each transaction."""
import io
import json
import math
import random
import uuid
import zipfile
from collections import defaultdict
from datetime import date, datetime

import pandas as pd
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select, func, cast, LargeBinary
from .models import Annotator, Dataset, Delivery, DeliveryItem, ErrorType, Inspection, Rework, ReworkEvent, Sample, Task

DEFAULT_ERRORS = ['音频质量错误', '文本与音频不匹配', '转写错误', '时间轴对齐错误', '标签错误', '格式错误', '其他']
SAMPLE_STATUSES = {'待标注', '标注中', '已完成', '已交付'}
QUALITY_STATUSES = {'待质检', '合格', '不合格', '待复检', '待验收'}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ROWS = 10_000
MAX_IMPORT_COLUMNS = 200
MAX_XLSX_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
MAX_SESSION_DATA_BYTES = 20 * 1024 * 1024


def ensure_error_types(session):
    existing = set(session.scalars(select(ErrorType.name)).all())
    for name in DEFAULT_ERRORS:
        if name not in existing:
            session.add(ErrorType(name=name))


class SampleInput(BaseModel):
    sample_id: str = Field(min_length=1, max_length=120)
    data_type: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=120)
    source: str = Field(min_length=1, max_length=200)
    batch: str = Field(min_length=1, max_length=120)
    status: str = '待标注'
    quality_status: str = '待质检'
    annotator_id: str = ''
    task_id: str = ''
    duration_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    content: str = ''

    @field_validator('sample_id', 'data_type', 'category', 'source', 'batch', mode='before')
    @classmethod
    def required_text(cls, value):
        if value is None or (isinstance(value, float) and math.isnan(value)) or not str(value).strip():
            raise ValueError('不能为空')
        return str(value).strip()

    @field_validator('annotator_id', 'task_id', 'content', mode='before')
    @classmethod
    def optional_text(cls, value):
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return ''
        return str(value)

    @field_validator('status')
    @classmethod
    def valid_status(cls, value):
        if value not in SAMPLE_STATUSES:
            raise ValueError('无效的标注状态')
        return value

    @field_validator('quality_status')
    @classmethod
    def valid_quality(cls, value):
        if value not in QUALITY_STATUSES:
            raise ValueError('无效的质量状态')
        return value


def _read_file(filename, data):
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError('文件超过 10 MB 上限，请拆分后上传')
    if not data:
        raise ValueError('文件为空')
    suffix = filename.lower().rsplit('.', 1)[-1]
    try:
        if suffix == 'csv':
            frame = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, encoding='utf-8-sig', nrows=MAX_IMPORT_ROWS + 1)
        elif suffix in ('xlsx', 'xls'):
            if suffix == 'xlsx':
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    entries = archive.infolist()
                    if len(entries) > 5000:
                        raise ValueError('Excel 内部文件数量过多，请检查文件格式')
                    if sum(item.file_size for item in entries) > MAX_XLSX_UNCOMPRESSED_BYTES:
                        raise ValueError('Excel 解压后的内容过大，请拆分文件')
            frame = pd.read_excel(io.BytesIO(data), dtype=str, keep_default_na=False, nrows=MAX_IMPORT_ROWS + 1)
        elif suffix == 'jsonl':
            rows = []
            for number, line in enumerate(data.decode('utf-8-sig').splitlines(), 1):
                if line.strip():
                    if len(rows) >= MAX_IMPORT_ROWS:
                        raise ValueError('文件超过 10000 行上限，请拆分后上传')
                    obj = json.loads(line)
                    if not isinstance(obj, dict):
                        raise ValueError(f'JSONL 第 {number} 行必须是对象')
                    rows.append(obj)
            frame = pd.DataFrame(rows)
        else:
            raise ValueError('仅支持 CSV、Excel（xlsx/xls）和 JSONL')
    except (UnicodeError, json.JSONDecodeError, pd.errors.ParserError, ImportError, zipfile.BadZipFile) as exc:
        raise ValueError(f'文件解析失败：{exc}') from exc
    if frame.empty:
        raise ValueError('文件没有数据行')
    if len(frame) > MAX_IMPORT_ROWS:
        raise ValueError('文件超过 10000 行上限，请拆分后上传')
    if len(frame.columns) > MAX_IMPORT_COLUMNS:
        raise ValueError('文件超过 200 列上限，请精简后上传')
    if frame.columns.duplicated().any():
        raise ValueError('文件包含重复列名')
    return frame


def import_dataset(session, name, filename, data, is_demo=False):
    name = str(name).strip()
    if not name:
        raise ValueError('请输入数据集名称')
    frame = _read_file(filename, data)
    existing_count = session.scalar(select(func.count(Sample.id))) or 0
    if existing_count + len(frame) > MAX_IMPORT_ROWS:
        raise ValueError('当前会话最多保存 10000 条样本，请使用更小的数据集')
    existing_bytes = session.scalar(select(func.coalesce(func.sum(
        func.length(cast(Sample.content, LargeBinary)) +
        func.length(cast(Sample.extra_json, LargeBinary))
    ), 0))) or 0
    incoming_bytes = sum(len(json.dumps(row, ensure_ascii=False, default=str).encode('utf-8'))
                         for row in frame.to_dict(orient='records'))
    if existing_bytes + incoming_bytes > MAX_SESSION_DATA_BYTES:
        raise ValueError('当前会话的数据超过 20 MB 上限，请使用更小的数据集')
    required = {'sample_id', 'data_type', 'category', 'source', 'batch'}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError('缺少必填列：' + '、'.join(sorted(missing)))
    source_ids = {str(v).strip() for v in frame['dataset_id'] if v is not None and not (isinstance(v, float) and math.isnan(v)) and str(v).strip()} if 'dataset_id' in frame else set()
    if len(source_ids) > 1:
        raise ValueError('一个文件只能包含一个 dataset_id')
    dataset_id = next(iter(source_ids), 'DS-' + uuid.uuid4().hex[:12])
    if len(dataset_id) > 80 or session.scalar(select(Dataset).where(Dataset.dataset_id == dataset_id)):
        raise ValueError('dataset_id 过长或已存在，请修改后重新导入')
    rows, ids = [], set()
    valid_fields = set(SampleInput.model_fields)
    for index, row in enumerate(frame.to_dict(orient='records'), 2):
        clean = {k: ('' if v is None or (isinstance(v, float) and math.isnan(v)) else v) for k, v in row.items()}
        for field in ('status', 'quality_status', 'duration_seconds'):
            if clean.get(field, '') == '':
                clean.pop(field, None)
        try:
            parsed = SampleInput.model_validate({k: v for k, v in clean.items() if k in valid_fields})
        except ValidationError as exc:
            raise ValueError(f'第 {index} 行数据无效：{exc.errors()[0]["loc"]} {exc.errors()[0]["msg"]}') from exc
        if parsed.sample_id in ids:
            raise ValueError(f'第 {index} 行 sample_id 重复：{parsed.sample_id}')
        ids.add(parsed.sample_id)
        if parsed.status == '已交付':
            raise ValueError(f'第 {index} 行：导入样本不能直接标记为已交付，请在平台完成质检与交付')
        if parsed.quality_status != '待质检':
            raise ValueError(f'第 {index} 行：导入样本的质量状态须为待质检，质检结果需在平台记录')
        # Preserve all user-supplied extra columns for delivery without changing their content.
        extra = {k: v for k, v in clean.items() if k not in valid_fields and k != 'dataset_id'}
        rows.append(Sample(dataset_id=dataset_id, **parsed.model_dump(), extra_json=json.dumps(extra, ensure_ascii=False, default=str), completed_at=datetime.now() if parsed.status in ('已完成', '已交付') else None))
    ds = Dataset(dataset_id=dataset_id, name=name, filename=filename, is_demo=is_demo)
    session.add(ds)
    session.add_all(rows)
    session.flush()
    return ds


def create_task(session, name, target, annotator_id='', due_date=None):
    if not str(name).strip() or int(target) <= 0:
        raise ValueError('任务名称不能为空，目标数量须大于零')
    if annotator_id and not session.scalar(select(Annotator).where(Annotator.annotator_id == annotator_id)):
        raise ValueError('标注员不存在')
    task = Task(task_id='TASK-' + uuid.uuid4().hex[:10], name=name.strip(), target=int(target), annotator_id=annotator_id, due_date=due_date)
    session.add(task)
    session.flush()
    return task


def sample_for_inspection(session, n, method='随机抽样', value=''):
    if int(n) <= 0:
        raise ValueError('抽样数量必须大于零')
    candidates = list(session.scalars(select(Sample).where(Sample.status == '已完成', Sample.quality_status == '待质检')).all())
    if method == '按标注员抽样':
        candidates = [x for x in candidates if x.annotator_id == value]
    elif method == '按数据批次抽样':
        candidates = [x for x in candidates if x.batch == value]
    elif method not in ('随机抽样', '分层抽样'):
        raise ValueError('未知抽样方式')
    if int(n) > len(candidates):
        raise ValueError(f'符合条件的待质检样本仅有 {len(candidates)} 条')
    if method != '分层抽样':
        return random.sample(candidates, int(n))
    # Proportionate allocation by category with largest remainders; random within each stratum.
    groups = defaultdict(list)
    for sample in candidates:
        groups[sample.category].append(sample)
    exact = {k: int(n) * len(v) / len(candidates) for k, v in groups.items()}
    allocation = {k: int(v) for k, v in exact.items()}
    for k in sorted(groups, key=lambda k: (-(exact[k] - allocation[k]), k))[:int(n) - sum(allocation.values())]:
        allocation[k] += 1
    result = []
    for key, group in groups.items():
        result.extend(random.sample(group, allocation[key]))
    random.shuffle(result)
    return result


def record_inspection(session, sample_pk, result, error_type='', note='', reviewer=''):
    sample = session.get(Sample, int(sample_pk))
    if not sample or sample.status != '已完成':
        raise ValueError('只能质检已完成样本')
    if result not in ('合格', '不合格'):
        raise ValueError('质检结果无效')
    if result == '不合格' and not session.scalar(select(ErrorType).where(ErrorType.name == error_type)):
        raise ValueError('不合格时必须选择已有错误类型')
    rework = session.scalar(select(Rework).where(Rework.sample_pk == sample.id, Rework.status != '已验收').order_by(Rework.id.desc()))
    if sample.quality_status == '待质检' and rework is None:
        stage = '初检'
    elif sample.quality_status == '待复检' and rework is not None and rework.status == '待复检':
        stage = '复检'
    else:
        raise ValueError('当前样本不处于可质检状态')
    inspection = Inspection(sample_pk=sample.id, result=result, error_type=error_type if result == '不合格' else '', note=note, reviewer=reviewer, stage=stage)
    session.add(inspection)
    session.flush()
    if stage == '初检':
        sample.quality_status = result
        if result == '不合格':
            rework = Rework(sample_pk=sample.id, inspection_id=inspection.id, error_type=error_type, status='待归因')
            session.add(rework)
            session.flush()
            session.add(ReworkEvent(rework_id=rework.id, from_status='', to_status='待归因', operator=reviewer, note=note))
    else:
        previous = rework.status
        rework.status = '待验收' if result == '合格' else '待归因'
        if result == '不合格':
            rework.error_type = error_type
        sample.quality_status = '待验收' if result == '合格' else '不合格'
        session.add(ReworkEvent(rework_id=rework.id, from_status=previous, to_status=rework.status, operator=reviewer, note=note))
    session.flush()
    return inspection


def advance_rework(session, rework_id, to_status, operator='', note='', reason='', assignee=''):
    obj = session.get(Rework, int(rework_id))
    if not obj:
        raise ValueError('返工记录不存在')
    expected = {'待归因': '待返工', '待返工': '待复检', '待验收': '已验收'}
    if expected.get(obj.status) != to_status:
        raise ValueError('状态转换不合法：复检需要通过人工质检完成')
    if obj.status == '待归因' and not reason.strip():
        raise ValueError('请填写错误归因')
    previous = obj.status
    obj.status = to_status
    if reason.strip():
        obj.reason = reason.strip()
    if assignee.strip():
        obj.assignee = assignee.strip()
    sample = session.get(Sample, obj.sample_pk)
    if to_status == '待复检':
        sample.quality_status = '待复检'
    elif to_status == '已验收':
        sample.quality_status = '合格'
    session.add(ReworkEvent(rework_id=obj.id, from_status=previous, to_status=to_status, operator=operator, note=note))
    session.flush()
    return obj


def create_delivery(session, batch, note='', due_date=None):
    batch = str(batch).strip()
    if not batch:
        raise ValueError('请选择批次')
    samples = list(session.scalars(select(Sample).where(Sample.batch == batch, Sample.quality_status == '合格', Sample.status == '已完成')).all())
    if not samples:
        raise ValueError('该批次没有可交付的合格样本')
    delivery = Delivery(delivery_id='DEL-' + uuid.uuid4().hex[:10], batch=batch, criteria='已完成且质检合格（返工须验收）', count=len(samples), note=note, due_date=due_date)
    session.add(delivery)
    session.flush()
    for sample in samples:
        session.add(DeliveryItem(delivery_id=delivery.id, sample_pk=sample.id))
        sample.status = '已交付'
    session.flush()
    return delivery


def metrics(session):
    samples = list(session.scalars(select(Sample)).all())
    inspections = list(session.scalars(select(Inspection).order_by(Inspection.created_at, Inspection.id)).all())
    first = {}
    for item in inspections:
        first.setdefault(item.sample_pk, item)
    inspected = {x.id for x in samples if x.id in first}
    final_pass = sum(s.quality_status == '合格' for s in samples if s.id in inspected)
    first_pass = sum(i.result == '合格' for i in first.values())
    failed_first = sum(i.result == '不合格' for i in first.values())
    tasks = list(session.scalars(select(Task).where(Task.status != '已取消')).all())
    deliveries = list(session.scalars(select(Delivery).where(Delivery.due_date.is_not(None))).all())
    def ratio(a, b):
        return {'numerator': a, 'denominator': b, 'value': a / b if b else None}
    # Accuracy is a sample-level QC proxy, not agreement against independent gold labels.
    return {
        'quality_rate': ratio(final_pass, len(inspected)),
        'first_pass_rate': ratio(first_pass, len(first)),
        'rework_rate': ratio(failed_first, len(first)),
        'annotation_accuracy': ratio(first_pass, len(first)),
        'task_completion_rate': ratio(sum(t.status == '已完成' for t in tasks), len(tasks)),
        'delivery_on_time_rate': ratio(sum(d.created_at.date() <= d.due_date for d in deliveries), len(deliveries)),
    }

