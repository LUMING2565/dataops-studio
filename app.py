"""DataOps Studio: 本地数据运营与质量管理工作台。"""
from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
import logging

import pandas as pd
import plotly.express as px
import streamlit as st
from sqlalchemy import select

from dataops.db import get_session, init_db
from dataops.models import Annotator, Dataset, Delivery, DeliveryItem, ErrorType, Inspection, Rework, ReworkEvent, Sample, Task
from dataops import services


st.set_page_config(page_title="DataOps Studio", page_icon="◈", layout="wide")
st.markdown("""
<style>
.block-container {padding-top: 2rem; max-width: 1500px;}
h1, h2, h3 {letter-spacing: -.025em;}
[data-testid="stMetric"] {background: #f6f8fc; border: 1px solid #e8edf5; border-radius: 12px; padding: 14px;}
[data-testid="stMetric"] * {color: #172033 !important;}
[data-testid="stSidebar"] {border-right: 1px solid #e8edf5;}
div[data-testid="stForm"] {border: 1px solid #e8edf5; border-radius: 12px;}
</style>
""", unsafe_allow_html=True)


def records(model):
    """读取模型全部公开列，供表格和图表使用。"""
    with get_session() as session:
        rows = session.scalars(select(model)).all()
        return pd.DataFrame([{col.name: getattr(row, col.name) for col in model.__table__.columns} for row in rows],
                            columns=[col.name for col in model.__table__.columns])


def run_action(fn, success="操作已保存。", rerun=True):
    try:
        value = fn()
        if rerun:
            st.session_state["flash_success"] = success
            st.rerun()
        else:
            st.success(success)
        return value
    except (ValueError, TypeError) as exc:
        st.error(str(exc))
    except Exception:
        logging.exception("DataOps Studio operation failed")
        st.error("操作未完成，请检查输入后重试。若问题持续，请联系项目维护者。")
    return None


def table(df, empty="暂无数据"):
    if df.empty:
        st.info(empty)
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)


def title(name, description):
    st.title(name)
    st.caption(description)


try:
    init_db()
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()
except Exception:
    logging.exception("DataOps Studio initialization failed")
    st.error("暂时无法启动演示环境，请稍后重试。")
    st.stop()


def load_demo():
    from dataops.demo import seed_demo
    with get_session() as session:
        return seed_demo(session)


with st.sidebar:
    st.markdown("## ◈ DataOps Studio")
    st.caption("数据生产与质量管理工作台")
    page = st.radio("工作空间", ["数据运营 Dashboard", "数据集管理", "任务管理", "标注员管理", "质量抽检", "错误分类", "返工管理", "数据交付", "数据分析报告"], label_visibility="collapsed")
    st.divider()
    st.caption("公开演示环境 · 请勿输入个人信息或敏感数据，也不要分享带会话参数的网址。")
    if st.button("加载 Demo 数据", use_container_width=True, help="生成标记为 Demo 的合成记录；重复点击不会重复导入。"):
        run_action(load_demo, "Demo 数据已准备好。")

if "flash_success" in st.session_state:
    st.success(st.session_state.pop("flash_success"))


def commit_call(function, *args, **kwargs):
    with get_session() as session:
        result = function(session, *args, **kwargs)
        session.commit()
        return result


def fmt_rate(item):
    value = item.get("value")
    return "—" if value is None else f"{value:.1%}"


def snapshot():
    return {"samples": records(Sample), "tasks": records(Task), "annotators": records(Annotator),
            "inspections": records(Inspection), "reworks": records(Rework), "deliveries": records(Delivery)}


def show_metrics():
    with get_session() as session:
        metrics = services.metrics(session)
    definitions = [
        ("数据合格率", "quality_rate", "当前合格样本 / 曾接受质检的样本"),
        ("一次通过率", "first_pass_rate", "初检合格样本 / 已初检样本"),
        ("返工率", "rework_rate", "初检不合格样本 / 已初检样本"),
        ("标注准确率", "annotation_accuracy", "初检判定正确的样本 / 已初检样本；以人工质检判定为代理"),
        ("任务完成率", "task_completion_rate", "已完成任务 / 未取消任务"),
        ("交付及时率", "delivery_on_time_rate", "按期交付单 / 设置截止日期的交付单"),
    ]
    cols = st.columns(3)
    for i, (label, key, definition) in enumerate(definitions):
        item = metrics[key]
        cols[i % 3].metric(label, fmt_rate(item), help=definition)
        cols[i % 3].caption(f"{item['numerator']} / {item['denominator']} · {definition}")
    st.caption("统计范围：当前数据库全部记录，包含标记为 Demo 的数据。分母为 0 时显示 —。")


def chart_data():
    data = snapshot()
    s, ins, annot = data["samples"], data["inspections"], data["annotators"]
    if not s.empty:
        completed = s[s["completed_at"].notna()].copy()
        completed["完成日期"] = pd.to_datetime(completed["completed_at"]).dt.date
        if not annot.empty:
            completed = completed.merge(annot[["annotator_id", "cost_per_hour"]], on="annotator_id", how="left")
            completed["估算成本"] = completed["duration_seconds"].fillna(0) * completed["cost_per_hour"].where(completed["cost_per_hour"] > 0) / 3600
        else:
            completed["估算成本"] = float("nan")
    else:
        completed = pd.DataFrame()
    if not ins.empty:
        ins = ins.sort_values(["created_at", "id"]).copy()
        initial = ins[ins["stage"] == "初检"].drop_duplicates("sample_pk", keep="first")
        initial["质检日期"] = pd.to_datetime(initial["created_at"]).dt.date
    else:
        initial = pd.DataFrame()
    return s, ins, completed, initial


def show_charts():
    s, ins, completed, initial = chart_data()
    left, right = st.columns(2)
    with left:
        st.subheader("每日完成量")
        if completed.empty:
            st.info("暂无完成记录。")
        else:
            d = completed.groupby("完成日期").size().reset_index(name="完成量")
            st.plotly_chart(px.bar(d, x="完成日期", y="完成量", color_discrete_sequence=["#4f6bed"]), use_container_width=True)
    with right:
        st.subheader("初检合格率趋势")
        if initial.empty:
            st.info("暂无初检记录。")
        else:
            d = initial.assign(合格=initial["result"].eq("合格").astype(int)).groupby("质检日期").agg(合格=("合格", "sum"), 抽检数=("合格", "size")).reset_index()
            d["合格率"] = d["合格"] / d["抽检数"]
            fig = px.line(d, x="质检日期", y="合格率", markers=True, hover_data=["合格", "抽检数"])
            fig.update_yaxes(tickformat=".0%", range=[0, 1])
            st.plotly_chart(fig, use_container_width=True)
    left, right = st.columns(2)
    with left:
        st.subheader("不同批次当前通过率")
        if s.empty or initial.empty:
            st.info("暂无已质检样本。")
        else:
            d = s[s["id"].isin(initial["sample_pk"])].copy()
            d["合格"] = d["quality_status"].eq("合格").astype(int)
            d = d.groupby("batch").agg(合格=("合格", "sum"), 已质检=("合格", "size")).reset_index()
            d["通过率"] = d["合格"] / d["已质检"]
            fig = px.bar(d, x="batch", y="通过率", hover_data=["合格", "已质检"], labels={"batch": "批次"})
            fig.update_yaxes(tickformat=".0%", range=[0, 1])
            st.plotly_chart(fig, use_container_width=True)
    with right:
        st.subheader("错误类型分布")
        bad = ins[ins["result"] == "不合格"] if not ins.empty else ins
        if bad.empty:
            st.info("暂无不合格质检记录。")
        else:
            d = bad.groupby("error_type").size().reset_index(name="次数")
            st.plotly_chart(px.pie(d, names="error_type", values="次数", hole=.55), use_container_width=True)
    st.subheader("标注员效率与成本")
    if completed.empty:
        st.info("暂无完成记录。")
    else:
        d = completed.groupby("annotator_id", dropna=False).agg(完成数=("id", "size"), 平均秒数=("duration_seconds", "mean"), 估算成本=("估算成本", lambda x: x.sum(min_count=1))).reset_index()
        table(d.round(2))
        known = completed["估算成本"].notna().sum()
        cost_text = f"{completed['估算成本'].sum():.2f}" if known else "暂无数据"
        st.caption(f"已录时薪样本的估算生产成本：{cost_text}（覆盖 {known} / {len(completed)} 条已完成样本）。成本 = 处理秒数 ÷ 3600 × 标注员时薪；未录入时薪不计入，不含其他成本。")


if page == "数据运营 Dashboard":
    title("DataOps Studio", "AI 训练数据运营与质量管理平台 · 公开演示")
    st.markdown("从数据导入、任务分配、人工质检到返工验收和批次交付，体验完整的数据生产流程。")
    st.info("演示数据、质量结果和成本均为合成示例，不代表真实业务成果；本应用没有接入模型 API。")
    st.warning("请仅输入可公开的测试数据，不要上传私人或敏感数据。云端会话闲置过期或实例重启后数据会丢失；请勿分享操作后的带会话参数网址。")
    if st.button("加载 Demo 数据", key="home_load_demo", type="primary", help="加载 5 个批次和 10 名标注员的合成数据"):
        run_action(load_demo, "Demo 数据已准备好。")
    with st.expander("如何体验完整流程与技术架构", expanded=False):
        st.markdown("""
1. 点击「加载 Demo 数据」，或者在 **数据集管理** 导入合成 CSV、Excel、JSONL。
2. 在 **任务管理** 分配已导入样本并标记完成；或使用已有的 Demo 样本。
3. 在 **质量抽检** 随机或分层抽样，人工判定不合格并选择错误类型。
4. 在 **返工管理** 记录归因和返工，再到质量抽检复检；通过后回到返工管理验收。
5. 在 **数据交付** 创建批次交付单，下载合格数据 CSV 和 Markdown 报告。

技术架构：Streamlit 界面 · Python / Pydantic 业务校验 · SQLAlchemy / SQLite 存储 · Pandas / Plotly 分析。云端数据仅供临时演示，会话闲置过期或实例重启后会丢失。

指标卡显示分子和分母。标注准确率仅为人工初检通过率的代理，不是独立金标准准确率；生产成本仅为录入工时和时薪后的估算。
""")
    st.subheader("数据运营 Dashboard")
    show_metrics()
    st.divider()
    show_charts()

elif page == "数据集管理":
    title("数据集管理", "导入和浏览数据样本。CSV 使用 UTF-8 编码，Excel 使用首个工作表。")
    st.warning("请仅导入可公开的合成或测试数据，不要上传私人、客户或其他敏感数据。单个文件最多 10 MB，每个会话最多 10,000 条样本。")
    st.info("必填列：sample_id、data_type、category、source、batch；可选列：dataset_id、status、quality_status、annotator_id、task_id、duration_seconds、content。未知列会保留；导入质量状态必须为待质检。")
    with st.form("import_dataset"):
        name = st.text_input("数据集名称")
        upload = st.file_uploader("选择文件", type=["csv", "xlsx", "xls", "jsonl"])
        submitted = st.form_submit_button("导入数据集", type="primary")
        if submitted:
            if not name.strip() or upload is None:
                st.error("请填写数据集名称并选择文件。")
            elif upload.size > 10 * 1024 * 1024:
                st.error("文件超过 10 MB 限制，请缩小文件后重试。")
            else:
                run_action(lambda: commit_call(services.import_dataset, name.strip(), upload.name, upload.getvalue()), "数据集导入成功。")
    st.subheader("数据集")
    table(records(Dataset))
    st.subheader("样本")
    samples = records(Sample)
    if not samples.empty:
        batch_options = ["全部"] + sorted(samples["batch"].dropna().astype(str).unique().tolist())
        b = st.selectbox("按批次筛选", batch_options)
        if b != "全部":
            samples = samples[samples["batch"] == b]
    table(samples)

elif page == "任务管理":
    title("任务管理", "创建任务，将样本分配给标注员并记录完成进度。")
    ann = records(Annotator)
    ids = ann["annotator_id"].tolist() if not ann.empty else []
    if not ids:
        st.info("请先在标注员管理中添加人员。")
    else:
        with st.form("task_create"):
            name = st.text_input("任务名称")
            c1, c2, c3 = st.columns(3)
            target = c1.number_input("目标数量", min_value=1, value=10, step=1)
            owner = c2.selectbox("负责人", ids)
            due = c3.date_input("截止日期", value=date.today())
            if st.form_submit_button("创建任务", type="primary"):
                run_action(lambda: commit_call(services.create_task, name.strip(), int(target), owner, due), "任务已创建。")
    tasks, samples = records(Task), records(Sample)
    if not tasks.empty:
        completed_counts = samples[samples["status"].isin(["已完成", "已交付"])].groupby("task_id").size() if not samples.empty else pd.Series(dtype=int)
        tasks["完成数量"] = tasks["task_id"].map(completed_counts).fillna(0).astype(int)
        tasks["目标完成率"] = (tasks["完成数量"] / tasks["target"]).map(lambda x: f"{x:.1%}")
    table(tasks)
    if not tasks.empty and not samples.empty:
        st.subheader("分配样本并记录标注")
        sample_labels = {int(r.id): f"{r.dataset_id} / {r.sample_id} · {r.batch} · {r.status}" for r in samples.itertuples()}
        with st.form("sample_assign"):
            sid = st.selectbox("样本", list(sample_labels), format_func=lambda x: sample_labels[x])
            task_id = st.selectbox("关联任务", tasks["task_id"].tolist())
            person = st.selectbox("标注员", ids)
            state = st.selectbox("标注状态", ["待标注", "标注中", "已完成"])
            seconds = st.number_input("处理时间（秒）", min_value=0.0, step=1.0)
            if st.form_submit_button("保存样本进度"):
                def update_sample():
                    with get_session() as session:
                        obj = session.get(Sample, sid)
                        if obj.quality_status != "待质检":
                            raise ValueError("已质检样本不可在此修改；请通过返工流程处理。")
                        obj.task_id, obj.annotator_id, obj.status, obj.duration_seconds = task_id, person, state, seconds
                        obj.completed_at = (obj.completed_at or datetime.now()) if state == "已完成" else None
                        session.commit()
                run_action(update_sample)
    if not tasks.empty:
        with st.form("task_status"):
            tid = st.selectbox("任务", tasks["task_id"].tolist())
            state = st.selectbox("任务状态", ["待开始", "进行中", "已完成", "已取消"])
            if st.form_submit_button("更新任务状态"):
                def update_task():
                    with get_session() as session:
                        obj = session.scalar(select(Task).where(Task.task_id == tid))
                        obj.status = state
                        obj.completed_at = (obj.completed_at or datetime.now()) if state == "已完成" else None
                        session.commit()
                run_action(update_task)

elif page == "标注员管理":
    title("标注员管理", "维护标注员，查看完成量、人工质检结果和处理效率。")
    with st.form("annotator_add"):
        c1, c2, c3 = st.columns(3)
        aid = c1.text_input("标注员 ID")
        name = c2.text_input("姓名")
        cost = c3.number_input("时薪（成本估算用）", min_value=0.0, step=1.0)
        if st.form_submit_button("添加标注员", type="primary"):
            def add_annotator():
                if not aid.strip() or not name.strip():
                    raise ValueError("标注员 ID 和姓名不能为空。")
                with get_session() as session:
                    if session.scalar(select(Annotator).where(Annotator.annotator_id == aid.strip())):
                        raise ValueError("标注员 ID 已存在。")
                    session.add(Annotator(annotator_id=aid.strip(), name=name.strip(), cost_per_hour=cost))
                    session.commit()
            run_action(add_annotator)
    ann, s, ins = records(Annotator), records(Sample), records(Inspection)
    if not ann.empty:
        summary = []
        for a in ann.itertuples():
            done = s[(s["annotator_id"] == a.annotator_id) & (s["status"].isin(["已完成", "已交付"]))]
            first = ins[(ins["sample_pk"].isin(done["id"])) & (ins["stage"] == "初检")].sort_values("id").drop_duplicates("sample_pk") if not ins.empty else ins
            good = int((first["result"] == "合格").sum()) if not first.empty else 0
            bad = int((first["result"] == "不合格").sum()) if not first.empty else 0
            summary.append({"标注员 ID": a.annotator_id, "姓名": a.name, "Demo": a.is_demo, "完成数量": len(done), "初检合格数量": good, "初检不合格数量": bad, "一次通过率": f"{good / (good + bad):.1%}" if good + bad else "—", "平均处理秒数": round(done["duration_seconds"].mean(), 1) if not done.empty else None, "时薪": a.cost_per_hour})
        table(pd.DataFrame(summary))
    else:
        st.info("暂无标注员。")
    st.caption("一次通过率 = 初检合格数 / 已初检数；平均处理时间 = 已完成样本处理时间之和 / 已完成样本数。")

elif page == "质量抽检":
    title("质量抽检", "抽取已完成且待质检的样本，再逐条记录人工判断。")
    samples = records(Sample)
    eligible = samples[(samples["status"] == "已完成") & (samples["quality_status"] == "待质检")]
    with st.form("sampling"):
        method = st.selectbox("抽样方式", ["随机抽样", "分层抽样", "按标注员抽样", "按数据批次抽样"])
        st.caption("分层抽样按 category 的样本占比分配；标注员或批次筛选仅对对应抽样方式生效。")
        value = st.text_input("标注员 ID 或批次（对应抽样方式时必填）")
        count = st.number_input("抽样数量", min_value=1, value=1, step=1)
        if st.form_submit_button("执行抽样", type="primary"):
            def sample_action():
                if method in ("按标注员抽样", "按数据批次抽样") and not value.strip():
                    raise ValueError("请填写对应的标注员 ID 或批次。")
                with get_session() as session:
                    return [s.id for s in services.sample_for_inspection(session, int(count), method, value.strip())]
            chosen = run_action(sample_action, "抽样完成，请在下方逐条质检。", rerun=False)
            if chosen is not None:
                st.session_state["sampled_ids"] = chosen
    st.caption(f"当前符合初检条件：{len(eligible)} 条。抽样选择保存在当前会话中；质检记录写入数据库，云端会话到期或实例重启后会丢失。")
    chosen_ids = st.session_state.get("sampled_ids", [])
    if chosen_ids:
        table(samples[samples["id"].isin(chosen_ids)])
    st.subheader("人工质检 / 复检")
    reviewable = samples[(samples["status"] == "已完成") & (samples["quality_status"].isin(["待质检", "待复检"]))]
    if reviewable.empty:
        st.info("暂无可质检样本。")
    else:
        # Sampled items come first, while allowing deliberate manual selection of any pending item.
        reviewable = reviewable.assign(_priority=~reviewable["id"].isin(chosen_ids)).sort_values(["_priority", "id"])
        labels = {int(r.id): f"{r.dataset_id} / {r.sample_id} · {r.batch} · {r.quality_status}" for r in reviewable.itertuples()}
        selected_id = st.selectbox("选择样本", list(labels), format_func=lambda x: labels[x])
        selected_row = reviewable[reviewable["id"] == selected_id].drop(columns="_priority")
        table(selected_row)
        errors = records(ErrorType)["name"].tolist()
        with st.form("inspect"):
            result = st.radio("人工判定", ["合格", "不合格"], horizontal=True)
            error = st.selectbox("错误类型（不合格时必选）", errors)
            reviewer = st.text_input("质检员")
            note = st.text_area("质检备注")
            if st.form_submit_button("保存质检结果", type="primary"):
                run_action(lambda: commit_call(services.record_inspection, selected_id, result, error if result == "不合格" else "", note, reviewer), "质检结果已保存；不合格记录会进入返工。")
    st.subheader("质检历史")
    table(records(Inspection))

elif page == "错误分类":
    title("错误分类", "维护质检时可选择的错误类型。")
    with st.form("error_add"):
        name = st.text_input("错误类型名称")
        description = st.text_area("描述")
        if st.form_submit_button("添加错误类型", type="primary"):
            def add_error():
                if not name.strip():
                    raise ValueError("错误类型不能为空。")
                with get_session() as session:
                    if session.scalar(select(ErrorType).where(ErrorType.name == name.strip())):
                        raise ValueError("错误类型已存在。")
                    session.add(ErrorType(name=name.strip(), description=description.strip()))
                    session.commit()
            run_action(add_error)
    table(records(ErrorType))
    st.caption("错误分类会随每次不合格质检记录保存；同一样本复检不合格可再次记录。")

elif page == "返工管理":
    title("返工管理", "发现问题 → 错误归因 → 任务返工 → 复检 → 验收。")
    work = records(Rework)
    table(work)
    active = work[work["status"] != "已验收"]
    if not active.empty:
        labels = {int(r.id): f"返工 #{r.id} · 样本 #{r.sample_pk} · {r.status} · {r.error_type}" for r in active.itertuples()}
        rid = st.selectbox("选择返工记录", list(labels), format_func=lambda x: labels[x])
        current = active.loc[active["id"] == rid, "status"].iloc[0]
        transitions = {"待归因": "待返工", "待返工": "待复检", "待验收": "已验收"}
        if current == "待复检":
            st.info("请前往质量抽检页面对该样本进行复检；复检通过进入待验收，失败则重新归因。")
        elif current in transitions:
            with st.form("rework_action"):
                operator = st.text_input("操作人")
                reason = st.text_area("错误归因（从待归因进入待返工时必填）")
                assignee = st.text_input("返工负责人")
                note = st.text_area("操作备注")
                if st.form_submit_button(f"推进至：{transitions[current]}", type="primary"):
                    run_action(lambda: commit_call(services.advance_rework, rid, transitions[current], operator, note, reason, assignee), "返工状态和时间已记录。")
    st.subheader("状态变更记录")
    table(records(ReworkEvent))

elif page == "数据交付":
    title("数据交付", "按批次验收并导出已完成、质检合格且返工已验收的数据。")
    samples, deliveries = records(Sample), records(Delivery)
    eligible = samples[(samples["status"] == "已完成") & (samples["quality_status"] == "合格")]
    batches = sorted(eligible["batch"].unique().tolist())
    st.caption("质量标准：标注状态为已完成且质量状态为合格。返工样本须通过复检并验收；同一条样本不会重复交付。")
    if not batches:
        st.info("暂无符合标准的待交付样本。")
    else:
        batch = st.selectbox("待验收批次", batches)
        table(eligible[eligible["batch"] == batch])
        with st.form("delivery_create"):
            has_due = st.checkbox("设置交付截止日期")
            due = st.date_input("截止日期", value=date.today())
            note = st.text_area("交付备注")
            if st.form_submit_button("验收并创建交付单", type="primary"):
                run_action(lambda: commit_call(services.create_delivery, batch, note, due if has_due else None), "交付单已生成，样本已标记为已交付。")
    st.subheader("交付记录")
    table(deliveries)
    if not deliveries.empty:
        selected = st.selectbox("选择交付单", deliveries["id"].tolist(), format_func=lambda x: deliveries.loc[deliveries["id"] == x, "delivery_id"].iloc[0])
        row = deliveries[deliveries["id"] == selected].iloc[0]
        items = records(DeliveryItem)
        out = samples[samples["id"].isin(items.loc[items["delivery_id"] == selected, "sample_pk"])].merge(
            records(Dataset)[["dataset_id", "is_demo"]], on="dataset_id", how="left")
        demo_count = int(out["is_demo"].fillna(False).sum())
        table(out)
        csv = out.to_csv(index=False).encode("utf-8-sig")
        report = (f"# DataOps Studio 交付报告\n\n交付单：{row['delivery_id']}\n\n批次：{row['batch']}\n\n交付数量：{row['count']}\n\nDemo 样本：{demo_count}；非 Demo 样本：{len(out) - demo_count}\n\n质量标准：{row['criteria']}\n\n交付时间：{row['created_at']}\n\n截止日期：{row['due_date'] if pd.notna(row['due_date']) else '未设置'}\n\n备注：{row['note']}\n\n数据来源：当前数据库；Demo 数据为合成演示数据。\n")
        c1, c2 = st.columns(2)
        c1.download_button("下载合格数据 CSV", csv, file_name=f"{row['delivery_id']}.csv", mime="text/csv", use_container_width=True)
        c2.download_button("下载交付报告", report.encode("utf-8-sig"), file_name=f"{row['delivery_id']}_report.md", mime="text/markdown", use_container_width=True)

elif page == "数据分析报告":
    title("数据分析报告", "查看全库指标及趋势，导出当前统计快照。")
    show_metrics()
    show_charts()
    with get_session() as session:
        report_metrics = services.metrics(session)
    report = pd.DataFrame([{"指标": k, "分子": v["numerator"], "分母": v["denominator"], "比率": v["value"]} for k, v in report_metrics.items()])
    st.download_button("下载指标 CSV", report.to_csv(index=False).encode("utf-8-sig"), file_name="dataops_metrics.csv", mime="text/csv")

