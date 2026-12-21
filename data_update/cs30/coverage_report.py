"""Generate a self-contained school comparison from a verified release."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .engine import TITLE

TEMPLATE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>导师采集 · 30 校覆盖核对</title><style>
*{box-sizing:border-box}body{margin:0;background:#f6f8f9;color:#162a38;font:14px/1.58 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1460px;margin:auto;padding:38px 4vw}header{display:flex;justify-content:space-between;align-items:end;border-bottom:1px solid #c6d4d9;padding-bottom:20px}h1{font-size:clamp(24px,3vw,39px);letter-spacing:-.7px;margin:2px 0 3px;font-weight:740}h2{margin:0;font-size:20px}p{margin:5px 0;color:#4d6271}.kicker{color:#00786a;font-size:12px;letter-spacing:1.8px;font-weight:730}.overview{display:grid;grid-template-columns:repeat(4,1fr);gap:28px;margin:24px 0 32px}.overview article{border-bottom:2px solid #b7d3d2;padding:0 0 12px}.overview b{font-size:clamp(24px,3vw,38px);display:block;line-height:1.35}.overview article:first-child b{color:#007367}small{color:#4d6271;font-size:12px}select,input,button{font:inherit;color:inherit}input,select{max-width:100%;border:1px solid #ccd7dc;border-radius:6px;padding:8px 12px;background:white}button{cursor:pointer;border:0;background:transparent;padding:0;font-weight:650}button:focus-visible{outline:2px solid #007567}.bar{display:flex;align-items:end;flex-wrap:wrap;gap:10px}.bar>div{margin-right:auto}.table{overflow:auto;margin-top:15px;background:white;border:1px solid #d7e1e4;border-radius:9px;max-height:70vh}table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px}th,td{padding:10px;text-align:right;white-space:nowrap;border-bottom:1px solid #e7edef}th{background:#133646;color:white;font-weight:600;position:sticky;top:0;z-index:3}td:first-child,th:first-child{text-align:left;position:sticky;left:0}td:first-child{background:#fff;z-index:1;font-weight:590}th:first-child{z-index:4}td small{margin-left:9px}tr.all td{font-weight:700;background:#e4ebef}tbody tr:hover td{outline:1px solid #95b3ba;outline-offset:-1px}.bars{display:grid;grid-template-columns:repeat(2,1fr);column-gap:60px;row-gap:4px;margin:14px 0 28px}.line{display:grid;grid-template-columns:minmax(130px,2fr) 2fr 95px 60px;gap:11px;align-items:center;border-bottom:1px solid #e2eaed;padding:9px 0;font-size:13px}.line span:nth-last-child(-n+2){text-align:right}meter{width:100%;height:12px}meter::-webkit-meter-bar{background:#dce7eb;border:none}meter::-webkit-meter-optimum-value{background:#238575}section{margin:24px 0}aside{border-left:3px solid #ce9040;padding:8px 17px;background:#fffbf3;color:#573709}aside summary{cursor:pointer;font-weight:bold}.foot{padding:12px 0 24px;font-size:13px}label{display:grid;gap:3px;font-size:12px;color:#425c69}@media(max-width:840px){main{padding:22px 14px}.overview,.bars{gap:10px}.overview{grid-template-columns:1fr 1fr}.bars{grid-template-columns:1fr}.line{grid-template-columns:1.9fr 1fr 76px 54px;gap:6px}header{display:block}.bar>div{width:100%}td,th{padding:9px}.line span{font-size:12px}}
@media(max-width:620px){td:first-child,th:first-child{white-space:normal;width:92px;min-width:92px;max-width:108px}td:first-child small{display:none}.bar{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.bar>div,.bar label:first-of-type{grid-column:1/-1}.bar select{width:100%}}
</style><main><header><div><div class="kicker" id="date"></div><h1>30 校导师字段覆盖率</h1><p id="scope"></p></div><small>按学校与导师的任职记录计数</small></header>
<div class="overview" id="overview"></div>
<div class="bar"><div><h2>逐校比较</h2><p>点击表头排序。把鼠标停在百分比上可看分子与分母。</p></div><label>检索学校<input id="filter" placeholder="中英文校名或缩写"></label><label>查看字段<select id="group"></select></label><label>显示方式<select id="mode"><option value="rate">覆盖率</option><option value="count">有值人数</option><option value="miss">缺失人数</option></select></label></div>
<div class="table"><table><thead id="head"></thead><tbody id="body"></tbody></table></div>
<section><aside><details><summary id="warn"></summary><div id="issues"></div></details></aside></section>
<section><h2>全部字段</h2><p>这里的分母为全部学校的任职记录，不随上方检索改变。</p><div id="bars" class="bars"></div></section>
<p class="foot">引用覆盖按各来源的并集计算，不累加不同数据库中的引用次数。直接研究证据来自名录和具名页面。含推断的研究方向还包括论文标题和会议映射。头像文件头只验证文件类型。未取得的字段保持未知，不能据此认定无人招生或没有论文。</p></main>
<script id="data" type="application/json">__PAYLOAD__</script><script>
const $=id=>document.getElementById(id), data=JSON.parse($('data').textContent), D=data.report, names=data.names, total=D.total;
const groups={'引用来源':['any_citation','scholar','openalex','semantic_scholar','multiple_citations','unflagged_citation','work_backed_citation'],'主页与研究':['verified_page','personal_homepage','photo','photo_readable','direct_research','any_research','dblp'],'论文与来源':['papers','published_papers','preprints','dblp_papers','oa_papers','s2_papers','home_papers','orcid_papers','crossref_papers'],'课题组与招生':['group','members','alumni','alumni_outcomes','career','admissions','guidance','contact','visitor_policy','summer','quota'],'自报统计':['aggregate','aggregate_publications']};
const labels={any_citation:'任一总引用',scholar:'Google Scholar',openalex:'OpenAlex',semantic_scholar:'Semantic Scholar',multiple_citations:'多源有值',unflagged_citation:'未标冲突',personal_homepage:'个人页',verified_page:'核实名字',photo:'头像网址',photo_readable:'可读图片',direct_research:'直接方向',any_research:'方向含推断',dblp:'DBLP',papers:'含预印本及待核',published_papers:'有发表标记',preprints:'有预印本',dblp_papers:'DBLP',oa_papers:'OpenAlex',s2_papers:'S2',home_papers:'个人网站',orcid_papers:'ORCID',crossref_papers:'Crossref',work_backed_citation:'多篇佐证',guidance:'申请指引',contact:'联系说明',visitor_policy:'实习或访问指引',group:'组链接',members:'组员',alumni:'校友',alumni_outcomes:'校友去向',career:'校友履历',admissions:'招生说明',summer:'暑研',quota:'计划名额',aggregate:'自报人数',aggregate_publications:'自报发文'};
function el(tag,parent,text,cls){const e=document.createElement(tag); if(text!=null)e.textContent=text;if(cls)e.className=cls;parent.append(e);return e}
const pct=(n,b)=>b?(n*100/b).toFixed(1)+'%':'—', num=n=>n.toLocaleString('en-US');
$('date').textContent='CS  /  '+D.day+'   ·   采集质量核对';$('scope').textContent=Object.keys(names).length+' 所学校　'+num(total.records)+' 条任职记录';
for(const k of ['any_citation','direct_research','photo_readable','dblp']){let d=el('article',$('overview'));el('span',d,D.metrics[k]);el('b',d,pct(total[k],total.records));el('small',d,num(total[k])+' / '+num(total.records))}
for(const g of Object.keys(groups))el('option',$('group'),g);
let sort='any_citation', order=1;const display=(r,k)=>$('mode').value==='count'?r[k]:$('mode').value==='miss'?r.records-r[k]:r[k]/(r.records||1);
function draw(){const keys=groups[$('group').value],q=$('filter').value.trim().toLowerCase();$('head').replaceChildren();$('body').replaceChildren();let h=el('tr',$('head'));
for(const k of ['school','records',...keys]){const b=el('button',el('th',h),(k==='records'?'记录数':k==='school'?'学校':labels[k])+(sort===k?(order>0?' ↑':' ↓'):''));b.onclick=()=>{order=sort===k?-order:1;sort=k;draw()}}
const set=Object.keys(names).filter(k=>names[k].join(' ').toLowerCase().includes(q)||k.includes(q));
set.sort((a,b)=>order*(sort==='school'?names[a][0].localeCompare(names[b][0],'zh'):sort==='records'?D.schools[a].records-D.schools[b].records:display(D.schools[a],sort)-display(D.schools[b],sort)));
for(const k of ['',...set]){const r=k?D.schools[k]:total,row=el('tr',$('body'),null,k?'':'all');let school=el('td',row,k?names[k][0]:'全体学校');if(k)el('small',school,names[k][1]);el('td',row,num(r.records));for(const f of keys){const cell=el('td',row,$('mode').value==='rate'?pct(r[f],r.records):num(display(r,f)));cell.title=D.metrics[f]+' · '+r[f]+' / '+r.records;if(k){let v=r[f]/(r.records||1);cell.style.backgroundColor=v===0?'#f8f5f0':'rgba(26,155,132,'+(0.03+.32*v)+')'}}}
}
$('filter').oninput=$('mode').onchange=draw;$('group').onchange=()=>{sort=groups[$('group').value][0];order=1;draw()};draw();
for(const [k,label] of Object.entries(D.metrics)){const row=el('div',$('bars'),null,'line');el('span',row,label);const m=el('meter',row);m.max=total.records;m.value=total[k];el('span',row,num(total[k]));el('span',row,pct(total[k],total.records))}
$('warn').textContent='本轮触发 '+D.alerts.length+' 条采集告警，点击查看';const reasons={empty_school:'无已核实任职',partial_directory:'部分校方名录不可用',directory_unavailable:'无可用校方名录',roster_loss:'任职数异常下降',low_coverage:'可用记录偏少',citation_outage:'全校无引用读数',same_id_drop:'同批记录覆盖率下降'};
for(const a of D.alerts){el('div',$('issues'),names[a.school][0]+' · '+(reasons[a.reason]||a.reason)+' '+(D.metrics[a.field]||'')+(a.n!=null?' '+(a.count??a.after)+' / '+a.n:''))}
</script></html>"""


def export(folder):
    report = json.loads((folder / "质量监控.json").read_bytes())
    index = json.loads((folder / TITLE / "覆盖与来源.json").read_bytes())
    names = {s["school_key"]: [s["name_zh"], s["short"], s["school"]] for s in index["schools"]}
    payload = json.dumps(dict(report=report, names=names), ensure_ascii=False).replace("<", r"\u003c")
    (folder / "30校字段覆盖.html").write_text(TEMPLATE.replace("__PAYLOAD__", payload), encoding="utf-8")
    with (folder / "逐校字段覆盖.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "学校",
                "学校标识",
                "记录数",
                *[v + t for v in report["metrics"].values() for t in (" · 有值", " · 覆盖率")],
            ]
        )
        for k, row in [("all", report["total"]), *report["schools"].items()]:
            writer.writerow(
                [
                    names.get(k, ["全体学校"])[0],
                    k,
                    row["records"],
                    *[
                        value
                        for field in report["metrics"]
                        for value in (
                            row[field],
                            f"{row[field] / row['records']:.2%}" if row["records"] else "",
                        )
                    ],
                ]
            )


if __name__ == "__main__":
    import sys

    export(Path(sys.argv[1]))
