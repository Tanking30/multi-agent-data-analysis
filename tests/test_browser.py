"""Exercise the compiled React app, real local API and isolated browser downloads."""

import json
import re
import socket
import threading
import time
from datetime import date, timedelta
from urllib.parse import urlparse

import pytest
import uvicorn
from playwright.sync_api import sync_playwright, expect

from studio.api import create_app
from studio.provider import Config, Provider
from studio.storage import ROOT

ARTIFACTS = ROOT / "test-results" / "ui"


@pytest.fixture(scope="module")
def local_server(tmp_path_factory):
    config = uvicorn.Config(
        create_app(tmp_path_factory.mktemp("browser"), Provider(Config())),
        host="127.0.0.1",
        port=0,
        access_log=False,
        log_level="error",
    )
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < until
                time.sleep(0.03)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(30)
            assert not thread.is_alive()


@pytest.fixture(scope="module")
def browser():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as driver:
        app = driver.chromium.launch(channel="chrome", headless=True)
        yield app
        app.close()


@pytest.fixture
def page(local_server, browser):
    p = browser.new_page(viewport={"width": 1440, "height": 970}, locale="zh-CN")
    p.set_default_timeout(15000)
    errors = []

    def guard(route):
        if urlparse(route.request.url).hostname != "127.0.0.1":
            errors.append("unexpected network request")
            route.abort()
        else:
            route.continue_()

    p.route("**/*", guard)
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("response", lambda r: errors.append(str(r.status)) if r.status >= 400 else None)
    p.goto(local_server)
    p.wait_for_load_state("networkidle")
    yield p
    p.close()
    assert not errors


def btn(page, name):
    return page.get_by_role("button", name=name, exact=True)


def label(page, name):
    return page.get_by_label(name, exact=True)


def shot(page, name):
    page.screenshot(path=ARTIFACTS / f"{name}.png", animations="disabled")


def verify(page, status="已核验"):
    expect(page.locator(".result .status")).to_have_text(status, timeout=25000)


def send(page, question):
    label(page, "分析问题").fill(question)
    label(page, "分析问题").press("Enter")
    expect(page.locator(".result h1")).to_have_text(question, timeout=25000)


def download(page, name):
    with page.expect_download() as response:
        page.get_by_role("link", name=name, exact=True).click()
    return response.value.path().read_text(encoding="utf-8-sig")


def test_home_and_private_mode(page):
    shot(page, "01-home")
    btn(page, "离线模式").click()
    expect(btn(page, "启用真实模型")).to_be_disabled()
    btn(page, "保持离线").click()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    shot(page, "02-mobile")
    btn(page, "打开导航").click()
    btn(page, "模拟工单").click()
    expect(page.locator("dialog")).to_contain_text("仅保存在本机")
    page.keyboard.press("Escape")
    expect(page.locator("dialog")).to_have_count(0)


def test_business_growth_heatmap_and_windows(page):
    btn(page, "载入用户行为与交易").click()
    expect(page.locator(".intro")).to_contain_text("44,683")
    btn(page, "数据设置").click()
    btn(page, "业务指标").click()
    expect(label(page, "用户编号")).to_have_value("用户编号")
    expect(label(page, "注册时间")).to_have_value("注册日期")
    shot(page, "20-business-settings")
    btn(page, "取消").click()
    btn(page, "按渠道查看留存率").click()
    verify(page)
    expect(page.locator(".heatmap tbody tr")).to_have_count(4)
    expect(page.locator(".metric strong").first).to_have_text("43.83%")
    shot(page, "21-cohorts")
    assert "2820,1236" in download(page, "CSV")
    html = download(page, "报告")
    assert "hsl(218" in html and "D30" in html and "U100" not in html
    btn(page, "调整条件").click()
    label(page, "分组字段").select_option("")
    label(page, "留存观察日").select_option("7")
    btn(page, "开始分析").click()
    expect(page.locator(".heatmap tbody tr")).to_have_count(142)
    expect(page.locator(".heatmap td").last).to_have_text("—")
    expect(page.locator(".metric strong")).to_have_text("33.11%")
    send(page, "预测用户未来 7 天流失风险")
    verify(page)
    expect(page.locator(".result")).to_contain_text("Brier")
    expect(page.locator(".result")).to_contain_text("未来数据验证")
    shot(page, "22-churn")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    shot(page, "23-churn-mobile")


def test_business_ads_drill_and_forecast(page):
    btn(page, "载入广告投放日报").click()
    btn(page, "按渠道比较广告投放效果").click()
    verify(page)
    expect(page.locator(".metric strong")).to_have_count(6)
    expect(page.locator(".metric strong").first).to_have_text("3.24%")
    shot(page, "24-ads")
    page.locator("rect.interactive").first.click()
    expect(page.locator(".metric strong").first).to_have_text("4.46%")
    btn(page, "另起问题").click()
    btn(page, "为什么销售额下降了？").click()
    verify(page)
    expect(btn(page, "地区对销售额变化的贡献")).to_be_visible()
    page.locator("rect.interactive").first.click()
    expect(page.locator(".criteria")).to_contain_text("渠道 = 推荐")
    expect(btn(page, "地区对销售额变化的贡献")).to_be_visible()
    btn(page, "另起问题").click()
    btn(page, "分析条件").click()
    label(page, "统计指标").select_option("business:forecast")
    label(page, "预测天数").fill("14")
    shot(page, "25-forecast-conditions")
    btn(page, "开始分析").click()
    verify(page)
    expect(page.locator(".metric strong").first).to_have_text("¥107,266.00")
    assert "2027-01-03" in download(page, "CSV")
    assert "独立回测" in download(page, "报告")
    shot(page, "26-forecast")


def test_business_manual_event_mapping(page):
    data = "时间,账户,行为类型\n2026-01-01 10:00,001,展示\n2026-01-01 10:01,001,付款\n2026-01-02 10:02,002,展示\n"
    page.locator("input[type=file]").first.set_input_files(
        {"name": "事件.csv", "mimeType": "text/csv", "buffer": data.encode()}
    )
    btn(page, "业务指标").click()
    label(page, "用户编号").select_option("账户")
    label(page, "漏斗步骤（按顺序，逗号分隔）").fill("展示，付款")
    label(page, "活跃事件（逗号分隔）").fill("付款")
    btn(page, "确认并分析").click()
    send(page, "转化漏斗")
    verify(page)
    expect(page.locator(".metric strong").first).to_have_text("50.00%")
    send(page, "日活")
    verify(page)
    expect(page.locator(".metric strong").first).to_have_text("1 人")
    btn(page, "数据设置").click()
    btn(page, "业务指标").click()
    expect(label(page, "漏斗步骤（按顺序，逗号分隔）")).to_have_value("展示，付款")
    expect(label(page, "用户编号")).to_have_value("账户")


def test_long_active_history_month_followup_and_mean_card(page):
    data = "日期,用户编号,订单号\n" + "".join(
        f"{date(2019, 1, 1) + timedelta(days=i)},A,{i}\n" for i in range(1826)
    )
    data += "2023-01-01,B,2001\n2023-01-01,B,2002\n2023-01-05,B,2003\n"
    page.locator("input[type=file]").first.set_input_files(
        {"name": "跨年订单.csv", "mimeType": "text/csv", "buffer": data.encode()}
    )
    btn(page, "确认并分析").click()
    btn(page, "日活 DAU怎么样？").click()
    verify(page)
    expect(page.locator(".result")).to_contain_text("1,826 天")
    expect(page.locator(".result")).to_contain_text("订单记录")
    assert "2019-01-01" in download(page, "CSV")
    cursor = page.get_by_role("slider", name="查看趋势日期")
    cursor.hover()
    expect(page.locator(".tooltip")).to_contain_text("2021-")
    cursor.press("Home")
    expect(page.locator(".tooltip")).to_contain_text("2019-01-01")
    cursor.press("ArrowRight")
    expect(page.locator(".tooltip")).to_contain_text("2019-01-02")
    cursor.press("End")
    expect(page.locator(".tooltip")).to_contain_text("2023-12-31")
    expect(page.locator(".plot-svg path")).to_have_count(1)
    page.mouse.move(0, 0)
    shot(page, "27-long-activity")
    send(page, "2023年日活")
    verify(page)
    send(page, "我只要一月份的日活")
    verify(page)
    expect(page.locator(".criteria span")).to_contain_text(["2023-01-01 至 2023-01-31"])
    expect(page.locator(".metric strong").first).to_have_text("1 人")
    send(page, "一月份平均日活")
    verify(page)
    expect(page.locator(".metric").first).to_contain_text("日均活跃用户数")
    expect(page.locator(".metric strong").first).to_have_text("1.06 人")
    expect(page.locator(".claim.fact").first).to_contain_text("33 人天 ÷ 31 天")
    assert "期间去重 2 人" in download(page, "报告")
    assert "统计天数" in download(page, "CSV")
    shot(page, "28-average-dau")
    btn(page, "数据表").click()
    expect(page.locator(".result-table").first.locator("tbody tr")).to_have_count(31)
    expect(page.locator(".result-table").last).to_contain_text("1.0645")
    btn(page, "查看计算依据").click()
    expect(page.locator("dialog")).to_contain_text("期间去重人数")
    page.keyboard.press("Escape")
    btn(page, "调整条件").click()
    expect(label(page, "首张指标卡")).to_have_value("mean")
    label(page, "首张指标卡").select_option("last")
    btn(page, "开始分析").click()
    expect(page.locator(".metric strong").first).to_have_text("1 人")
    page.set_viewport_size({"width": 390, "height": 844})
    send(page, "2023年一月份平均日活")
    verify(page)
    expect(page.locator(".metric strong").first).to_have_text("1.06 人")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    shot(page, "29-average-dau-mobile")


def test_upload_preview_group_filter_and_formula(page):
    data = (
        "地区,代码,销量,收入,日期,手机\n华东,001,2,50,2026-01-01,13800000000\n"
        "华南,002,1,10,2026-01-03,13800000001\n华东,003,1,,2026-01-04,13800000002\n"
    )
    page.locator("input[type=file]").first.set_input_files(
        {"name": "销量.csv", "mimeType": "text/csv", "buffer": data.encode()}
    )
    btn(page, "数据预览").click()
    assert page.locator("tbody tr").first.locator("td").all_text_contents() == [
        "华东",
        "001",
        "2",
        "50",
        "2026-01-01",
        "••••",
    ]
    shot(page, "03-preview")
    btn(page, "字段检查").click()
    expect(page.locator(".field-row")).to_have_count(6)
    btn(page, "自定义指标").click()
    btn(page, "添加指标").click()
    label(page, "指标名").fill("均价")
    label(page, "字段一").select_option("收入")
    label(page, "字段二").select_option("销量")
    label(page, "单位").fill("元")
    btn(page, "确认并分析").click()
    label(page, "分析问题").wait_for()
    btn(page, "数据设置").click()
    btn(page, "数据预览").click()
    assert page.locator("th").all_text_contents() == ["地区", "代码", "销量", "收入", "日期", "手机"]
    btn(page, "取消").click()
    btn(page, "分析条件").click()
    label(page, "统计指标").select_option("sum")
    label(page, "指标字段").select_option("收入")
    label(page, "分组字段").select_option("地区")
    page.get_by_role("checkbox", name="计算各组在筛选后总量中的占比").check()
    shot(page, "04-conditions")
    btn(page, "开始分析").click()
    verify(page)
    expect(page.locator(".metric strong")).to_have_text("60")
    bar = page.locator("rect.interactive").first
    bar.hover()
    expect(page.locator(".tooltip")).to_contain_text("华东")
    bar.click()
    expect(page.locator(".metric strong")).to_have_text("50")
    expect(page.locator(".criteria .added")).to_contain_text("华东")
    btn(page, "上一轮").click()
    expect(page.locator(".metric strong")).to_have_text("60")
    btn(page, "数据表").click()
    expect(page.locator(".result-table").last).to_contain_text("83.33%")
    btn(page, "另起问题").click()
    send(page, "均价")
    expect(page.locator(".metric strong")).to_contain_text("15.00")
    assert "13800000000" not in download(page, "CSV")
    send(page, "手机有哪些？")
    verify(page, "无法核实")


def csv_upload(name, text):
    return {"name": name + ".csv", "mimeType": "text/csv", "buffer": text.encode()}


def test_batch_file_picker_separate_and_switch(page):
    with page.expect_file_chooser() as chooser:
        btn(page, "选择文件（可多选）").click()
    assert chooser.value.is_multiple()
    chooser.value.set_files(
        [
            csv_upload("华北", "门店,销售额\n天津,40\n北京,36"),
            csv_upload("空文件", ""),
            csv_upload("华南", "城市,销量\n深圳,11"),
        ]
    )
    expect(page.locator(".batch-file")).to_have_count(3)
    expect(page.get_by_role("alert")).to_contain_text("文件为空")
    expect(btn(page, "确认独立导入")).to_be_disabled()
    btn(page, "移除 空文件.csv").click()
    btn(page, "检查设置").first.click()
    label(page, "数据集名称").fill("华北门店销售")
    btn(page, "保留设置").click()
    btn(page, "确认独立导入").click()
    expect(page.locator("dialog")).to_contain_text("导入完成")
    expect(page.locator(".batch-file").first).to_contain_text("华北门店销售")
    btn(page, "开始分析").first.click()
    expect(page.locator(".intro h1")).to_have_text("华北门店销售")
    send(page, "销售额求和")
    verify(page)
    expect(page.locator(".metric strong")).to_have_text("76")
    page.locator(".library button").first.click()
    page.locator("dialog .record").filter(has_text="华南.csv").first.click()
    send(page, "销量求和")
    verify(page)
    expect(page.locator(".metric strong")).to_have_text("11")


def test_batch_drop_append_and_recover(page):
    page.locator(".dropzone").evaluate("""node => {
        const transfer = new DataTransfer()
        for (const [name, text] of [
            ['上半月.csv', '日期,销量\\n2026-10-01,30'],
            ['下半月.csv', '销量,日期\\n70,2026-10-31'],
            ['重复.csv', '日期,销量\\n2026-10-01,30'],
            ['列名有误.csv', '销量,城市\\n22,上海']
        ]) transfer.items.add(new File([text], name, {type: 'text/csv'}))
        node.dispatchEvent(new DragEvent('drop', {dataTransfer: transfer, bubbles: true, cancelable: true}))
    }""")
    btn(page, "上下追加").click()
    expect(page.locator("dialog")).to_contain_text("存在内容与工作表相同的文件")
    expect(btn(page, "预览追加结果")).to_be_disabled()
    btn(page, "移除 重复.csv").click()
    btn(page, "预览追加结果").click()
    expect(page.get_by_role("alert")).to_contain_text("缺少 日期，多出 城市")
    btn(page, "移除 列名有误.csv").click()
    btn(page, "预览追加结果").click()
    expect(page.locator(".sources")).to_contain_text("共 2 行，未去重")
    expect(page.locator("tbody tr")).to_have_count(2)
    btn(page, "确认并分析").click()
    send(page, "销量求和")
    verify(page)
    expect(page.locator(".metric strong")).to_have_text("100")
    btn(page, "数据设置").click()
    expect(page.locator(".sources")).to_contain_text("下半月.csv")


def test_batch_join_composite_multiple_tables_and_preview(page):
    folder = ROOT / "data" / "examples" / "左右关联"
    files = [folder / name for name in ("商品.csv", "订单.csv", "分部.csv")]
    page.locator("input[type=file]").first.set_input_files(files)
    btn(page, "左右关联").click()
    label(page, "主表").select_option("1")
    rules = page.locator(".join-rule")
    expect(rules).to_have_count(2)
    expect(btn(page, "预览关联结果")).to_be_disabled()
    label(rules.first, "主表字段").select_option("商品号")
    label(rules.first, "附表字段").select_option("商品编号")
    expect(label(rules.first, "附表字段").locator("option", has_text="手机")).to_have_count(0)
    label(rules.last, "主表字段").select_option("地区")
    label(rules.last, "附表字段").select_option("地区")
    label(rules.last, "关联方式").select_option("inner")
    btn(page, "预览关联结果").click()
    expect(page.get_by_role("alert")).to_contain_text("1 组重复值")
    btn(rules.first, "添加匹配字段").click()
    label(rules.first, "主表字段").last.select_option("地区")
    label(rules.first, "附表字段").last.select_option("区域")
    shot(page, "13-join")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.locator("dialog .scroll").evaluate("e => e.scrollWidth <= e.clientWidth")
    shot(page, "14-join-mobile")
    page.set_viewport_size({"width": 1440, "height": 970})
    btn(page, "预览关联结果").click()
    expect(page.locator(".sources")).to_contain_text("主表 4 行 → 关联后 3 行")
    expect(page.locator(".sources")).to_contain_text("匹配原主表 3 / 4 行（75.00%）")
    expect(page.locator("th", has_text="附表1_金额")).to_have_count(1)
    expect(page.locator("tbody")).not_to_contain_text("示例甲")
    shot(page, "15-join-preview")
    btn(page, "返回文件列表").click()
    expect(label(rules.first, "附表字段").last).to_have_value("区域")
    btn(page, "预览关联结果").click()
    btn(page, "确认并分析").click()
    btn(page, "分析条件").click()
    label(page, "统计指标").select_option("sum")
    label(page, "指标字段").select_option("金额")
    label(page, "分组字段").select_option("品类")
    btn(page, "开始分析").click()
    verify(page)
    expect(page.locator(".metric strong")).to_have_text("104")
    assert "食品" in download(page, "CSV")


def test_batch_add_file_preserves_restrictions(page):
    folder = ROOT / "data" / "examples" / "上下追加"
    page.locator("input[type=file]").first.set_input_files([folder / "上半月.csv", folder / "下半月.csv"])
    btn(page, "检查设置").first.click()
    btn(page, "字段检查").click()
    label(page, "角色").last.select_option("private")
    btn(page, "保留设置").click()
    page.locator("dialog input[type=file]").set_input_files(
        csv_upload("另一个月", "日期,销量\n2026-11-01,95")
    )
    expect(page.locator(".batch-file")).to_have_count(3)
    btn(page, "左右关联").click()
    expect(label(page, "主表字段").first.locator("option", has_text="销量")).to_have_count(0)
    btn(page, "上下追加").click()
    btn(page, "预览追加结果").click()
    expect(page.locator("tbody tr")).to_have_count(3)
    assert page.locator("tbody td:nth-child(2)").all_text_contents() == ["••••"] * 3


def test_payment_diagnostics_and_receipt(page):
    page.evaluate("""() => {
      const button=document.querySelector('[aria-label="载入渠道结构示例"]')
      button.addEventListener("click",()=>window.started=performance.now())
      const observer=new MutationObserver(()=>{
        if(document.querySelector(".working")) {window.first=performance.now()-window.started;observer.disconnect()}
      })
      observer.observe(document.body,{subtree:true,childList:true})
    }""")
    btn(page, "载入渠道结构示例").click()
    question = "上周华东支付 GMV 为什么下降？"
    btn(page, question).click()
    verify(page)
    first = page.evaluate("window.first")
    assert 0 <= first < 1000
    (ARTIFACTS / "timing.json").write_text(json.dumps({"first_status_ms": first}), encoding="utf8")
    expect(page.locator(".receipt")).to_contain_text("SIM-00001")
    expect(page.locator(".metric strong").first).to_have_text("¥800,000.00")
    shot(page, "05-payment")
    btn(page, "转化率贡献").click()
    page.locator(".visual").scroll_into_view_if_needed()
    shot(page, "06-channel")
    btn(page, "执行过程").click()
    for role in ("RAG", "Supervisor", "Python", "SQL", "Analysis", "Reviewer"):
        expect(page.locator("dialog")).to_contain_text(role)
    btn(page, "关闭").click()
    page.locator(".metric").first.click()
    expect(page.locator("dialog .sql")).to_contain_text("SELECT")
    shot(page, "07-evidence")
    btn(page, "关闭").click()
    btn(page, "反馈 C1").click()
    label(page, "问题类型").select_option("依据不足")
    page.locator("dialog textarea").fill("请复核本项")
    btn(page, "保存反馈").click()
    expect(page.locator("dialog")).to_contain_text("反馈已记录")
    page.keyboard.press("Escape")
    btn(page, "待复核反馈").click()
    expect(page.locator("dialog")).to_contain_text("请复核本项")
    page.keyboard.press("Escape")
    for fault, status in [("recheck", "已核验"), ("conflict", "部分完成"), ("unconfirmed", "已核验")]:
        label(page, "故障演练").select_option(fault)
        btn(page, "以相同条件重跑").click()
        page.locator(".question-meta").filter(has_text="演练").wait_for()
        verify(page, status)
        if fault == "recheck":
            btn(page, "执行过程").click()
            expect(page.locator("dialog")).to_contain_text("只重查渠道明细")
            shot(page, "08-recheck")
            btn(page, "关闭").click()
        if fault == "conflict":
            expect(page.locator(".result")).to_contain_text("差额 100 人")
            expect(btn(page, "转化率贡献")).to_have_count(0)
            shot(page, "09-partial")
            for fmt in ("报告", "CSV"):
                text = download(page, fmt)
                assert "部分完成" in text and "渠道结构贡献" not in text
        if fault == "unconfirmed":
            btn(page, "核对回执").click()
        expect(page.locator(".receipt")).to_contain_text("SIM-00001")
    btn(page, "查看工单").click()
    expect(page.locator(".incident")).to_have_count(1)
    expect(page.locator(".incident")).to_contain_text("4 次关联记录")
    shot(page, "10-ticket")


@pytest.mark.large
def test_workbook_and_parquet_switch(page):
    xlsx = ROOT / "data" / "acceptance" / "online_retail_II.xlsx"
    page.locator("input[type=file]").first.set_input_files(xlsx, timeout=60000)
    expect(page.locator("dialog")).to_contain_text("Year 2009-2010", timeout=30000)
    btn(page, "Year 2010-2011").click()
    btn(page, "数据预览").click(timeout=120000)
    expect(page.locator("tbody tr")).to_have_count(50)
    expect(page.locator("dialog")).to_contain_text("541,910 行")
    btn(page, "确认并分析").click()
    btn(page, "11 月销售额比上月怎么样？").click()
    verify(page, "待澄清")
    shot(page, "11-clarification")
    btn(page, "2011 年，正向开票额").click()
    verify(page)
    expect(page.locator(".metric strong").first).to_have_text("£1,509,496.33")
    send(page, "按客户所在国家看 11 月前三名")
    verify(page)
    assert [e.get_attribute("aria-label").split(" £")[0] for e in page.locator(".interactive").all()] == [
        "United Kingdom",
        "France",
        "EIRE",
    ]
    send(page, "只看英国呢")
    verify(page)
    for fmt in ("CSV", "报告"):
        text = download(page, fmt)
        assert "1325346.21" in text and "1509496.33" not in text
    send(page, "支付转化率提升了多少？")
    verify(page, "无法核实")
    btn(page, "新建分析").click()
    btn(page, "载入纽约出租车行程").click()
    page.locator(".intro").wait_for(timeout=120000)
    btn(page, "按上车时间，2024 年 1 月有多少条记录？").click()
    verify(page)
    expect(page.locator(".result")).to_contain_text("2,964,606")
    expect(page.locator(".result")).to_contain_text("共排除 18 条")
    expect(page.locator(".result")).not_to_contain_text(re.compile(r"United Kingdom|£|GMV"))
    shot(page, "12-taxi")
    send(page, "按上车区统计记录数前 3")
    verify(page)
    text = download(page, "CSV")
    assert text.index("145240") < text.index("143469") < text.index("142707")
    send(page, "现金乘客实际给的小费是不是更少？")
    verify(page, "无法核实")


@pytest.mark.large
def test_batch_official_workbook_and_parquet(page):
    source = ROOT / "data" / "acceptance"
    page.locator(".library button").first.click()
    with page.expect_file_chooser() as picker:
        btn(page, "导入文件（可多选）").click()
    assert picker.value.is_multiple()
    picker.value.set_files(
        [source / "online_retail_II.xlsx", source / "yellow_tripdata_2024-01.parquet"], timeout=120000
    )
    expect(page.locator(".batch-file").last).to_contain_text("2,964,624 行", timeout=120000)
    expect(btn(page, "确认独立导入")).to_be_disabled()
    label(page, "online_retail_II.xlsx 工作表").select_option("Year 2010-2011")
    expect(page.locator(".batch-file").first).to_contain_text("541,910 行", timeout=120000)
    expect(page.locator(".batch-file").last).to_contain_text("2,964,624 行")
    shot(page, "16-batch-official")
    btn(page, "确认独立导入").click()
    expect(btn(page, "开始分析")).to_have_count(2)
    btn(page, "开始分析").last.click()
    btn(page, "按上车时间，2024 年 1 月有多少条记录？").click()
    verify(page)
    expect(page.locator(".result")).to_contain_text("2,964,606")
