import {useEffect,useState} from 'react'
import {api} from './lib/api'
import './maintenance.css'

export type ClosedMaintenanceRecord = {
  id:number
  title:string
  status:string
  asset_identifier?:string|null
  resolution?:string|null
  completion_notes?:string|null
}

type HistoryEvent = {id:number;action:string;notes?:string|null;created_at:string;actor_name:string}
const PAGE_SIZE=10
const outcome=(record:ClosedMaintenanceRecord)=>record.resolution==='fixed'?'Fixed'
  :record.resolution==='not_fixed'?'Closed without a fix'
    :record.status==='rejected'?'Rejected':'Closed'

function ClosureTimeline({recordId,liveRevision}:{recordId:number;liveRevision?:string}) {
  const [events,setEvents]=useState<HistoryEvent[]>()
  const [error,setError]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    api<{data:HistoryEvent[]}>(`/maintenance-workflow/${recordId}/history`,{signal:controller.signal})
      .then(({data})=>{if(!controller.signal.aborted){setEvents(data);setError('')}})
      .catch(value=>{if(!controller.signal.aborted)setError(value.message)})
    return ()=>controller.abort()
  },[recordId,liveRevision])
  if(error)return <p className="form-message" role="alert">{error}</p>
  if(!events)return <p role="status">Loading activity…</p>
  if(!events.length)return <p>No activity was recorded for this report.</p>
  return <ol className="maintenance-closure-timeline">{events.map(event=><li key={event.id}>
    <strong>{event.action.replaceAll('_',' ')}</strong>
    <small>{event.actor_name} · {new Date(event.created_at).toLocaleString()}</small>
    {event.notes&&<p>{event.notes}</p>}
  </li>)}</ol>
}

export function MaintenanceClosureHistory({items,liveRevision}:{items:ClosedMaintenanceRecord[];liveRevision?:string}) {
  const [selected,setSelected]=useState<number|null>(null)
  const [currentPage,setPage]=useState(1)
  const records=items.filter(item=>item.status==='completed'||item.status==='rejected').sort((a,b)=>b.id-a.id)
  const pages=Math.max(1,Math.ceil(records.length/PAGE_SIZE))
  const page=Math.min(currentPage,pages)
  const visible=records.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE)
  return <section className="panel maintenance-closure-history">
    <h3>Closed maintenance history</h3>
    {!visible.length&&<p className="empty-state">No closed maintenance reports yet.</p>}
    {visible.map(record=><details key={record.id} open={selected===record.id}
      onToggle={event=>{const open=event.currentTarget.open;setSelected(value=>open?record.id:value===record.id?null:value)}}>
      <summary>
        <span><strong>{record.title}</strong><small>Report #{record.id}{record.asset_identifier&&` · ${record.asset_identifier}`}</small></span>
        <span className="maintenance-closure-outcome" data-outcome={record.resolution??record.status}>{outcome(record)}</span>
      </summary>
      {selected===record.id&&<div className="maintenance-closure-detail">
        {record.completion_notes&&<p className="maintenance-closure-reason"><strong>{record.resolution==='fixed'?'Repair notes':'Closure reason'}</strong>{record.completion_notes}</p>}
        <ClosureTimeline recordId={record.id} liveRevision={liveRevision}/>
      </div>}
    </details>)}
    {pages>1&&<nav className="pagination" aria-label="Closed maintenance pages">
      <span>Page {page} of {pages}</span>
      <div><button type="button" disabled={page===1} onClick={()=>setPage(page-1)}>Previous</button><button type="button" disabled={page===pages} onClick={()=>setPage(page+1)}>Next</button></div>
    </nav>}
  </section>
}
