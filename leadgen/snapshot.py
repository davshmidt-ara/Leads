"""A single, self-contained HTML file of the app with your current leads baked in.

Open it in any browser, or send it to someone, without Python. Browsing, filtering, editing drafts,
notes and outcomes all work in the page (changes stay in that browser tab). New searches, imports and
website lookups need the real app (python -m leadgen app <slug>).
"""
import json

from .app import PAGE, ApiError, App
from .sources import overture

SHIM = r"""
const _orig={}; DEMO.leads.forEach(l=>_orig[l.id]=l.draft);
const _tier=s=>s>=DEMO.hot?'hot':s>=DEMO.warm?'warm':'cold';
function _today(){const L=DEMO.leads;return [
 ['reply_now',L.filter(l=>l.status==='replied')],['inbound',L.filter(l=>l.status==='new'&&l.source==='inbound')],
 ['followups_due',L.filter(l=>l.due)],['first_touch',L.filter(l=>l.status==='new'&&l.source!=='inbound'&&l.score>=DEMO.warm).slice(0,25)],['close_out',[]]]}
function _report(key){const g={};DEMO.leads.forEach(l=>{const k=l[key]||'-';const r=g[k]=g[k]||{grp:k,leads:0,with_email:0,contacted:0,replied:0,won:0};
 r.leads++;if(l.email)r.with_email++;if(l.touches>0)r.contacted++;if(['replied','qualified','won'].includes(l.status))r.replied++;if(l.status==='won')r.won++});
 return Object.values(g).map(r=>({...r,reply_rate:r.contacted?Math.round(100*r.replied/r.contacted)+'%':'-'})).sort((a,b)=>b.won-a.won||b.replied-a.replied||b.leads-a.leads)}
const NEEDS_APP='This is a saved snapshot. Searching, importing and website lookups need the app running: python3 -m leadgen app '+DEMO.state.slug;
async function api(path,body){
  const [name,qs]=path.split('?'); const q=new URLSearchParams(qs||''); const L=DEMO.leads;
  if(name==='state'){const by={},tiers={hot:0,warm:0,cold:0},ag={};L.forEach(l=>{by[l.status]=(by[l.status]||0)+1;tiers[_tier(l.score)]++});
    _today().forEach(([k,v])=>ag[k]=v.length);return {...DEMO.state,total:L.length,tiers,with_email:L.filter(l=>l.email).length,by_status:by,agenda:ag,job:{running:false,log:[]}}}
  if(name==='leads'){if(q.get('view')==='today')return {groups:_today().filter(g=>g[1].length).map(([key,leads])=>({key,leads}))};
    const t=(q.get('q')||'').toLowerCase();const out=L.filter(l=>(!q.get('status')||l.status===q.get('status'))&&(!q.get('segment')||(l.segment||'-')===q.get('segment'))
      &&(!q.get('tier')||_tier(l.score)===q.get('tier'))&&(q.get('has')!=='email'||l.email)&&(q.get('has')!=='phone'||l.phone)
      &&(!t||[l.name,l.company,l.email,l.location,l.notes,l.signal,l.title].join(' ').toLowerCase().includes(t)));
    return {total:out.length,leads:out.slice(0,200)}}
  if(name==='lead'){const l=L.find(x=>String(x.id)===q.get('id'));if(!l)throw new Error('Lead not found.');return l}
  if(name==='categories')return {categories:DEMO.cats,suggested:DEMO.suggested,more:0};
  if(name==='report')return {source:_report('source'),segment:_report('segment')};
  if(name==='mark'){body.ids.forEach(id=>{const l=L.find(x=>x.id===id);if(!l)return;l.status=body.status;
    if(body.status==='contacted'){l.touches++;l.draft='';l.has_draft=false}});return {updated:body.ids.length}}
  if(name==='draft'){const l=L.find(x=>x.id===body.id);l.draft=body.text===undefined?_orig[l.id]:body.text;return {draft:l.draft}}
  if(name==='memo'){const l=L.find(x=>x.id===body.id);l.memo=body.text||'';return {saved:true}}
  throw new Error(NEEDS_APP);
}
"""


def build(slug, path, log=print):
    app = App(slug)
    store = app.store()
    try:
        rows = store.all()
    finally:
        store.close()
    leads = []
    for l in rows:
        v = app._view(l, full=True)
        v["title"] = l["title"]
        leads.append(v)
    state = app.state({})
    state.pop("job", None)
    cats, suggested = [], []
    s = state["search"]
    if s.get("lat") is not None:
        try:                                     # served from the local cache after the first search
            c = app.categories({"lat": [s["lat"]], "lon": [s["lon"]], "radius_km": [s["radius_km"]]})
            cats, suggested = c["categories"], c["suggested"]
        except (overture.OvertureError, ApiError, OSError, ValueError) as ex:
            log(f"(business types not included: {ex})")
    demo = {"state": state, "leads": leads, "cats": cats, "suggested": suggested,
            "hot": app.cfg["scoring"]["hot"], "warm": app.cfg["scoring"]["warm"]}
    data = json.dumps(demo, separators=(",", ":")).replace("</", "<\\/")
    start = PAGE.index("async function api(path,body){")
    end = PAGE.index("function msg(", start)
    page = PAGE[:start] + "const DEMO=" + data + ";\n" + SHIM + PAGE[end:]
    page = page.replace("<title>", "<title>Snapshot - ", 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    log(f"Wrote {path}: {len(leads)} leads, {len(page) // 1024} KB. It contains the leads' contact details;"
        " share it only with people who should see them.")
    return path
