import {useEffect,useState} from 'react'
import {api} from './lib/api'

type Period = 'all'|'week'|'month'|'year'|'custom'
type View = 'stock'|'totals'|'history'
type ReportItem = {store_id:number;store_name:string;item_id:number;name:string;kind:string;unit:string;available:number;received:number;issued:number;returned:number}
type Movement = {id:number;created_at:string;store_name:string;item_name:string;action:string;quantity:number;unit:string;reference:string;borrower:string|null;actor:string}
type Report = {
  summary:{stores:number;on_hand:number;received:number;consumed:number;lent:number;returned:number;outstanding_loans:number;overdue:number;requests:number}
  items:ReportItem[]
  materials:{id:number;name:string;category:string;kind:string;unit:string}[]
  stages:Record<string,number>
  period:{start:string|null;end:string|null}
  movements:Movement[]
  movements_meta:{total:number}
}

const PAGE_SIZE = 25
const views:Record<View,string>={stock:'Current stock',totals:'Movement totals',history:'Transaction history'}
const actions:Record<string,string>={receipt:'Received',issue:'Issued',return:'Returned'}
const storeTime = new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short',timeZone:'Africa/Addis_Ababa'})
function formatMovementDate(value:string) {
  return storeTime.format(new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(value)?value:`${value}Z`))
}

function downloadCsv(name:string, rows:(string|number)[][]) {
  const csv=rows.map(row=>row.map(value=>{
    const literal=String(value)
    const safe=typeof value==='string'&&/^[\s]*[=+\-@]/.test(literal)?`'${literal}`:literal
    return `"${safe.replaceAll('"','""')}"`
  }).join(',')).join('\r\n')
  const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}))
  const link=document.createElement('a')
  link.href=url
  link.download=name
  link.click()
  window.setTimeout(()=>URL.revokeObjectURL(url),1000)
}

function ReportPager({page,total,onChange}:{page:number;total:number;onChange:(page:number)=>void}) {
  const pages=Math.ceil(total/PAGE_SIZE)
  if(pages<2)return null
  return <nav className="store-pages" aria-label="Report pages">
    <button type="button" disabled={page===0} onClick={()=>onChange(page-1)}>Previous page</button>
    <span>Page {page+1} of {pages}</span>
    <button type="button" disabled={page+1>=pages} onClick={()=>onChange(page+1)}>Next page</button>
  </nav>
}

function SummaryBoxes({heading,values}:{heading:string;values:[string,number][]}) {
  return <section className="store-report-summary">
    <h3>{heading}</h3>
    <dl className="store-report-metrics">
      {values.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value.toLocaleString()}</dd></div>)}
    </dl>
  </section>
}

export function StoreReport({storeId,liveRevision,stages}:{storeId:string;liveRevision?:string;stages:Record<string,string>}) {
  const [view,setView]=useState<View>('stock')
  const [pages,setPages]=useState({stock:0,totals:0,history:0})
  const [period,setPeriod]=useState<Period>('all')
  const [materialId,setMaterialId]=useState('')
  const [draft,setDraft]=useState({start:'',end:''})
  const [dates,setDates]=useState({start:'',end:''})
  const [result,setResult]=useState<{path:string;data?:Report;error?:string}>()
  const query=new URLSearchParams({movement_skip:String(pages.history*PAGE_SIZE),movement_limit:String(PAGE_SIZE)})
  if(storeId!=='all')query.set('store_id',storeId)
  if(materialId)query.set('item_id',materialId)
  if(period==='custom'){
    if(dates.start)query.set('start',dates.start)
    if(dates.end)query.set('end',dates.end)
  }else if(period!=='all')query.set('period',period)
  const path=`/store/report?${query}`
  const current=result?.path===path?result:undefined
  const report=current?.data
  const page=pages[view]
  const stockRows=report?.items??[]
  const movementRows=stockRows.filter(row=>row.received||row.issued||row.returned)
  const rows=view==='totals'?movementRows:stockRows
  const total=view==='history'?report?.movements_meta.total??0:rows.length
  const pageRows=rows.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE)
  const pageMovements=report?.movements??[]
  const resetPages=()=>setPages({stock:0,totals:0,history:0})

  useEffect(()=>{
    const controller=new AbortController()
    api<Report>(path,{signal:controller.signal,cache:'no-store'}).then(data=>{
      if(controller.signal.aborted)return
      const lastPage=Math.max(0,Math.ceil(data.movements_meta.total/PAGE_SIZE)-1)
      if(pages.history>lastPage){
        setPages(value=>({...value,history:lastPage}))
      }else setResult({path,data})
    }).catch(error=>{
      if(!controller.signal.aborted)setResult(previous=>({path,data:previous?.path===path?previous.data:undefined,error:error.message}))
    })
    return ()=>controller.abort()
  },[path,pages.history,liveRevision])

  useEffect(()=>{
    if(report&&view!=='history'&&page>=Math.max(1,Math.ceil(total/PAGE_SIZE))){
      setPages(value=>({...value,[view]:Math.max(0,Math.ceil(total/PAGE_SIZE)-1)}))
    }
  },[report,view,page,total])

  function exportReport(){
    if(view==='history'){
      downloadCsv(`store-transactions-page-${page+1}.csv`,[
        ['Date','Store','Material','Action','Quantity','Unit','Reference','Borrower','Recorded by'],
        ...pageMovements.map(row=>[formatMovementDate(row.created_at),row.store_name,row.item_name,actions[row.action]??row.action,row.quantity,row.unit,row.reference,row.borrower??'',row.actor]),
      ])
      return
    }
    const columns=view==='stock'?['Available']:['Received','Issued','Returned']
    downloadCsv(`store-${view}.csv`,[
      ['Store','Material','Type','Unit',...columns],
      ...rows.map(row=>[row.store_name,row.name,row.kind,row.unit,...(view==='stock'?[row.available]:[row.received,row.issued,row.returned])]),
    ])
  }

  return <section className="store-report">
    <nav className="store-request-tabs" aria-label="Report views">
      {(Object.keys(views) as View[]).map(tab=><button key={tab} type="button" aria-pressed={view===tab} onClick={()=>setView(tab)}>{views[tab]}</button>)}
    </nav>
    <form className="store-report-controls" onSubmit={event=>{event.preventDefault();setDates(draft);resetPages()}}>
      <label>Period<select value={period} onChange={event=>{setPeriod(event.target.value as Period);resetPages()}}>
        <option value="all">All dates</option><option value="week">This week</option><option value="month">This month</option><option value="year">This year</option><option value="custom">Custom dates</option>
      </select></label>
      <label>Material<select value={materialId} onChange={event=>{setMaterialId(event.target.value);resetPages()}}>
        <option value="">All materials</option>
        {result?.data?.materials.map(item=><option key={item.id} value={item.id}>{item.name} · {item.category} ({item.unit})</option>)}
      </select></label>
      {period==='custom'&&<>
        <label>From<input type="date" value={draft.start} max={draft.end||undefined} onChange={event=>setDraft({...draft,start:event.target.value})}/></label>
        <label>To<input type="date" value={draft.end} min={draft.start||undefined} onChange={event=>setDraft({...draft,end:event.target.value})}/></label>
        <button type="submit">Apply dates</button>
      </>}
      <button type="button" disabled={!total} onClick={exportReport}>{view==='history'?'Export page CSV':'Download CSV'}</button>
    </form>
    {current?.error&&<p className="store-error" role="alert">{current.error}</p>}
    {!current&&<p className="store-empty" role="status">Loading report…</p>}
    {report&&<>
      <p className="store-hint">{view==='stock'?'Available balances are current. The period filter applies to movements and transactions.'
        :report.period.start||report.period.end?`${report.period.start??'Earliest'} to ${report.period.end??'latest'} · Addis Ababa time`:'All dates'}</p>
      {view==='stock'&&<>
        <SummaryBoxes heading="Current balances" values={[
          ['Stores',report.summary.stores],
          ['Available stock',report.summary.on_hand],
          ['Units on loan',report.summary.outstanding_loans],
          ['Overdue loans',report.summary.overdue],
        ]}/>
        <SummaryBoxes heading="Activity in the selected period" values={[
          ['Received',report.summary.received],
          ['Issued',report.summary.consumed+report.summary.lent],
          ['Consumed (issued consumables)',report.summary.consumed],
          ['Lent',report.summary.lent],
          ['Returned',report.summary.returned],
          ['Requests',report.summary.requests],
        ]}/>
      </>}
      {total===0?<p className="store-empty">{view==='stock'?'No stock matches this material filter.':'No transactions match these filters.'}</p>
        :<div className="store-table-wrap">{view==='history'?<table>
          <thead><tr><th>When</th><th>Store</th><th>Material</th><th>Action</th><th>Quantity</th><th>Reference</th><th>Borrower</th><th>Recorded by</th></tr></thead>
          <tbody>{pageMovements.map(row=><tr key={row.id}><td>{formatMovementDate(row.created_at)}</td><td>{row.store_name}</td><td>{row.item_name}</td><td>{actions[row.action]??row.action}</td><td>{row.quantity} {row.unit}</td><td>{row.reference}</td><td>{row.borrower||'—'}</td><td>{row.actor}</td></tr>)}</tbody>
        </table>:<table>
          <thead><tr><th>Store</th><th>Material</th><th>Type</th>{view==='stock'?<th>Available</th>:<><th>Received</th><th>Issued</th><th>Returned</th></>}</tr></thead>
          <tbody>{pageRows.map(row=><tr key={`${row.store_id}:${row.item_id}`}><td>{row.store_name}</td><td>{row.name}</td><td>{row.kind}</td>{view==='stock'
            ?<td>{row.available} {row.unit}</td>
            :<><td>{row.received} {row.unit}</td><td>{row.issued} {row.unit}</td><td>{row.returned} {row.unit}</td></>}</tr>)}</tbody>
        </table>}</div>}
      <ReportPager page={page} total={total} onChange={value=>setPages(previous=>({...previous,[view]:value}))}/>
      {view==='totals'&&report.summary.requests>0&&<><h3>Request status</h3><div className="store-status-list">{Object.entries(report.stages).map(([status,count])=><span key={status}><b>{count}</b> {stages[status]||status}</span>)}</div></>}
    </>}
  </section>
}
