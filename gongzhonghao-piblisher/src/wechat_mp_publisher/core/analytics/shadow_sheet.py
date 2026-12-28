"""One verified row per local Shadow report, independent of collection."""
from datetime import date
import math
from . import sheets, governance as g
from .release import TEST

TITLE="14 增量采集验收"
HEAD="验收日期 验收结果 连续有效天数 剩余天数 理论全量 原七天实下 增量计划 增量预计实下 对全量节省 对七天节省 历史活跃 历史基准已核验 阅读遗漏率 互动遗漏率 新增关注遗漏 等待出数 不可核验数 耗时（秒） Sheets请求 限频次数 重试次数 异常原因 处理建议".split()
NOTES={0:"北京时间，每日一条。无日报不补造记录。",1:"每日有效性，七日切换门槛另行审核。",
       7:"冻结计划中成功取得数据的作品数，等待出数不计入。",
       8:"1 − 增量计划 ÷ 理论全量",9:"1 − 增量预计实下 ÷ 原七天实下。负数代表下载更多。",
       12:"遗漏新增阅读 ÷ 已确认新增阅读。样本不完整或分母为零时留空。",
       13:"遗漏的新增点赞、收藏、分享之和 ÷ 全部对应正增量。无可比数据留空。",
       18:"采集与校验请求，不含本页回传。"}
COLORS={"合格":"C7F2DC","等待出数":"FFF0BC","验收失败":"FFD4D6","部分成功":"FFDFBE","未执行":"DFE6EF"}


def color(code):
    return dict(zip(("red","green","blue"),[int(code[i:i+2],16)/255 for i in (0,2,4)]))


def setup(sh):
    sid=140014
    def area(c,end,start=1):
        return dict(sheetId=sid,startRowIndex=start,endRowIndex=1000,startColumnIndex=c,endColumnIndex=end)
    props=dict(sheetId=sid,title=TITLE,gridProperties=dict(rowCount=1000,columnCount=len(HEAD),frozenRowCount=1,frozenColumnCount=2),
               tabColor=color("008679"))
    fmt=dict(backgroundColor=color("16475A"),textFormat=dict(bold=True,foregroundColor=color("FFFFFF")),
             horizontalAlignment="CENTER",verticalAlignment="MIDDLE")
    cells=[dict(userEnteredValue={"stringValue":h},userEnteredFormat=fmt,note=NOTES.get(i,"")) for i,h in enumerate(HEAD)]
    req=[{"addSheet":{"properties":props}},{"updateCells":dict(start={"sheetId":sid,"rowIndex":0,"columnIndex":0},
         rows=[{"values":cells}],fields="userEnteredValue,userEnteredFormat,note")}]
    for dim,start,end,width in [("ROWS",0,1,42),("COLUMNS",0,len(HEAD),126),("COLUMNS",21,23,350)]:
        req.append({"updateDimensionProperties":dict(range=dict(sheetId=sid,dimension=dim,startIndex=start,endIndex=end),
                    properties={"pixelSize":width},fields="pixelSize")})
    for start,end,style in [(8,10,{"numberFormat":{"type":"PERCENT","pattern":"0.00%"}}),
                            (12,14,{"numberFormat":{"type":"PERCENT","pattern":"0.00%"}}),(21,23,{"wrapStrategy":"WRAP"})]:
        req.append({"repeatCell":dict(range=area(start,end),cell={"userEnteredFormat":style},
                    fields="userEnteredFormat."+next(iter(style)))})
    for label,hexcode in COLORS.items():
        rule=dict(ranges=[area(1,2)],booleanRule=dict(condition=dict(type="TEXT_EQ",values=[{"userEnteredValue":label}]),
                  format=dict(backgroundColor=color(hexcode),textFormat={"bold":True})))
        req.append({"addConditionalFormatRule":{"index":0,"rule":rule}})
    req.append({"setBasicFilter":{"filter":{"range":area(0,len(HEAD),0)}}})
    sh.batch_update({"requests":req})


def row(report):
    r=report.get
    day=date.fromisoformat(report["验证日期"]).isoformat()
    streak=r("连续有效日",0)
    unknown=r("不可核验样本")
    reason="；".join(map(str,r("不合格原因",[])))
    if r("合格"):
        status,tip="合格","继续观察" if streak<7 else "查看七日最终报告，等待审核"
    elif not r("有效作品"):
        status,tip="未执行","核对任务日志和冻结计划"
    elif r("等待出数") and not unknown and not any(
            x in reason for x in ("异常","失败","限频","冲突","重复","公式")):
        status,tip="等待出数","等待平台更新，次日复核"
    elif isinstance(unknown,dict) and unknown and r("有效作品") and len(unknown)<r("有效作品"):
        status,tip="部分成功","核对不可验证样本及统计截止日"
    else:
        status,tip="验收失败","查看本地日报与任务日志"
    def fraction(num,den):
        return num/den if r("合格") and num is not None and den else None
    loss=r("遗漏新增",{})
    values=[day,status,streak,max(0,7-streak),r("有效作品"),r("原七天实际下载"),r("增量计划"),
        r("增量预计实际下载"),r("相对理论全量计划节省"),r("相对原七天实际下载预计节省"),
        r("历史重新活跃数量"),r("历史基准已核验"),fraction(loss.get("阅读"),r("已确认新增阅读")),
        fraction(r("遗漏互动"),r("已确认新增互动")),loss.get("关注") if not unknown else None,r("等待出数"),
        len(unknown) if isinstance(unknown,dict) else None,r("运行秒"),r("Sheets请求次数"),r("限频次数"),
        r("失败重试次数"),reason,tip]
    if r("合格"):
        values[14]=loss.get("关注")
    return ["" if v is None else round(v,10) if isinstance(v,float) else v for v in values]


def changes(grid, reports):
    g.require(grid and grid[0]==HEAD,"验收表表头变化")
    index={}
    for i,existing in enumerate(grid[1:],2):
        if not existing:
            continue
        key=date.fromisoformat(existing[0]).isoformat()
        g.require(key not in index and not any(str(v).startswith("=") for v in existing),"日期重复或含公式，停止写入")
        index[key]=i
    pending=[]
    n=len(grid)
    seen=set()
    for report in reports:
        new=row(report)
        key=new[0]
        g.require(key not in seen,"本地验收日期重复")
        seen.add(key)
        i=index.get(key)
        if i:
            old=(grid[i-1]+[""]*len(HEAD))[:len(HEAD)]
            new=[x if x=="" or not isinstance(x,float) or not isinstance(y,(int,float)) or not math.isclose(x,y,abs_tol=1e-11) else y for x,y in zip(new,old)]
            if old==new:
                continue
        else:
            n+=1
            i=n
        pending.append(dict(range=f"A{i}:W{i}",values=[new]))
    return pending


def sync(sid,reports):
    from ...cli import _account_id
    g.require(_account_id()==g.ACCOUNT and sid in (g.SID,TEST),"账号或表格不匹配")
    b=sheets.open_backend(spreadsheet_id=sid)
    g.require(b.sh.id==sid,"工作簿异常")
    if TITLE not in b.worksheet_titles():
        setup(b.sh)
    ws=sheets._sheets_retry(lambda:b.sh.worksheet(TITLE))
    def read():
        return list(sheets._sheets_retry(lambda:ws.get("A:W",value_render_option="FORMULA")))
    pending=changes(read(),reports)
    if pending:
        ws.batch_update(pending,value_input_option="RAW")
        g.require(not changes(read(),reports),"写后核验失败")
    return dict(gid=ws.id,reports=len(reports),changed=len(pending),calls=b.api_calls)


def target_spreadsheet_id():
    """Production Shadow writes the production workbook. Isolated runs may only write the test workbook."""
    import os
    from ..paths import default_data_dir, shadow_home

    env_sid = os.getenv("SPREADSHEET_ID", "").strip()
    isolated_home = shadow_home().resolve()
    production_home = (default_data_dir() / "shadow5").resolve()
    isolated = bool(
        os.getenv("WECHAT_RUNTIME_DIR", "").strip()
        or os.getenv("WECHAT_SHADOW_HOME", "").strip()
        or isolated_home != production_home
    )
    if isolated:
        g.require(env_sid and env_sid != g.SID, "隔离 Shadow 禁止写入生产验收表")
        g.require(env_sid == TEST, "隔离 Shadow 只能写入测试表")
        return env_sid
    return g.SID


def upload():
    from .shadow_run import BASE,save,load,datetime
    path=BASE/"sheet-sync.json"
    try:
        reports=[]
        for file in sorted(BASE.glob("????-??-??/report.json")):
            data=load(file)
            g.require(data["验证日期"]==file.parent.name,"日报日期与目录不一致")
            reports.append(data)
        result=sync(target_spreadsheet_id(),reports)
        save(path,dict(ok=True,time=datetime.now(g.TZ).isoformat(),spreadsheet_id=target_spreadsheet_id(),**result))
        print(result)
    except Exception as exc:
        save(path,dict(ok=False,time=datetime.now(g.TZ).isoformat(),error=type(exc).__name__))
        raise

