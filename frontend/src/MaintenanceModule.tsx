import { useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './lib/api'
import type { Page } from './lib/api'
import { MaintenanceQuickSummary } from './ReportsModule'
import {MaintenanceClosureHistory} from './MaintenanceClosureHistory'
import './maintenance.css'

type Request={id:number;title:string;details:string;priority:string;kind:string;status:string;resource_id:number;asset_id:number|null;asset_identifier:string|null;facility_id:number;technician_id:number|null;resolution:string|null;completion_notes:string|null}
type User={id:number;full_name:string;role_names:string[]}
type Resource={id:number;name:string;category?:string}
type Facility={id:number;name:string}
type History={id:number;action:string;from_status:string|null;to_status:string|null;notes:string;created_at:string;actor_name:string}

const pretty=(value:string|null|undefined)=>(value??'pending').replaceAll('_',' ')
const groupKey=(item:Request)=>`${item.resource_id}|${item.title}|${item.details}|${item.kind}`

export function MaintenanceModule({liveRevision,equipmentRevision}:{liveRevision?:string;equipmentRevision?:string} = {}){
  const[items,setItems]=useState<Request[]>([]),[users,setUsers]=useState<User[]>([]),[resources,setResources]=useState<Resource[]>([]),[facilities,setFacilities]=useState<Facility[]>([])
  const[assign,setAssign]=useState<Request|null>(null),[outsourced,setOutsourced]=useState<Request|null>(null),[tech,setTech]=useState(''),[history,setHistory]=useState<{item:Request;rows:History[]}|null>(null),[notice,setNotice]=useState(''),[tab,setTab]=useState<'summary'|'requests'|'history'>('summary')
  const[rejecting,setRejecting]=useState<Request|null>(null)
  const[closing,setClosing]=useState(false)
  const[rejectionError,setRejectionError]=useState('')
  const load=async(signal?:AbortSignal)=>{
    const [nextItems,nextUsers,nextResources,nextFacilities]=await Promise.all([
      api<{data:Request[]}>('/maintenance-workflow',{signal}),
      api<Page<User>>('/users?limit=100',{signal}),
      api<{data:Resource[]}>('/facility-resources',{signal}),
      api<Page<Facility>>('/facilities?limit=100',{signal}),
    ])
    if(signal?.aborted)return
    setItems(nextItems.data)
    setUsers(nextUsers.data)
    setResources(nextResources.data)
    setFacilities(nextFacilities.data)
  }
  useEffect(()=>{
    const controller=new AbortController()
    void load(controller.signal).catch(error=>{
      if(!controller.signal.aborted)setNotice(error.message)
    })
    return ()=>controller.abort()
  },[liveRevision,equipmentRevision])
  const maintainers=users.filter(u=>u.role_names.includes('maintainer'))
  const openItems=items.filter(item=>!['completed','rejected'].includes(item.status)),pendingCount=items.filter(item=>item.status==='pending').length
  const groups=useMemo(()=>Array.from(openItems.reduce((map,item)=>{const key=groupKey(item);map.set(key,[...(map.get(key)??[]),item]);return map},new Map<string,Request[]>()).values()),[openItems])
  async function approve(item:Request){try{await api(`/maintenance-workflow/${item.id}/approve`,{method:'POST',body:JSON.stringify({notes:'Approved for maintenance'})});await load();setNotice('Request approved.')}catch(e){setNotice(e instanceof Error?e.message:'Unable to approve request')}}
  async function reject(event:FormEvent<HTMLFormElement>){
    event.preventDefault()
    if(!rejecting)return
    const notes=String(new FormData(event.currentTarget).get('notes')??'').trim()
    setClosing(true)
    setRejectionError('')
    try{
      await api(`/maintenance-workflow/${rejecting.id}/reject`,{method:'POST',body:JSON.stringify({notes})})
      setRejecting(null)
      setTab('history')
      await load()
      setNotice('Rejection recorded in maintenance history.')
    }catch(error){setRejectionError(error instanceof Error?error.message:'Unable to reject request')}
    finally{setClosing(false)}
  }
  async function doAssign(){if(!assign||!tech)return;try{await api(`/maintenance-workflow/${assign.id}/assign`,{method:'POST',body:JSON.stringify({technician_id:Number(tech),notes:'Assigned by Coordinator'})});setAssign(null);setTech('');await load();setNotice('Maintainer assigned successfully.')}catch(e){setNotice(e instanceof Error?e.message:'Unable to assign maintainer')}}
  async function saveOutsourced(event:FormEvent<HTMLFormElement>){event.preventDefault();if(!outsourced)return;const data=new FormData(event.currentTarget);try{await api(`/maintenance-workflow/${outsourced.id}/outsourced-result`,{method:'POST',body:JSON.stringify({resolution:data.get('resolution'),notes:data.get('notes'),cost:Number(data.get('cost')||0)})});setOutsourced(null);setTab('history');await load();setNotice('Outsourced maintenance result recorded in history.')}catch(e){setNotice(e instanceof Error?e.message:'Unable to record outsourced maintenance')}}
  async function showHistory(item:Request){setHistory({item,rows:(await api<{data:History[]}>(`/maintenance-workflow/${item.id}/history`)).data})}
  return <div className="admin-module maintenance-module"><div className="module-heading"><p className="eyebrow">COORDINATOR / MAINTENANCE</p><h2>Maintenance control</h2><p>Review grouped facility reports, assign registered maintainers, or document outsourced repairs.</p></div>{notice&&<div className="form-message maintenance-notice">{notice}<button onClick={()=>setNotice('')}>×</button></div>}<div className="assistant-tabs maintenance-tabs"><button className={tab==='summary'?'active':''} onClick={()=>setTab('summary')}>Quick summary</button><button className={tab==='requests'?'active alert-tab':''} onClick={()=>setTab('requests')}>Requests · {openItems.length}{pendingCount>0&&<span className="tab-alert">{pendingCount}</span>}</button><button className={tab==='history'?'active':''} onClick={()=>setTab('history')}>Closed history</button></div>{tab==='history'?<MaintenanceClosureHistory items={items} liveRevision={liveRevision}/>:tab==='summary'?<MaintenanceQuickSummary user={{role_names:['super_admin'],assigned_facility_id:null}} items={items} resources={resources} facilities={facilities}/>:<><div className="maintenance-stats"><div><strong>{pendingCount}</strong><span>Pending review</span></div><div><strong>{items.filter(x=>x.status==='assigned'||x.status==='in_progress').length}</strong><span>Active work</span></div><div><strong>{items.filter(x=>x.resolution==='fixed').length}</strong><span>Fixed</span></div><div><strong>{items.filter(x=>x.resolution==='not_fixed').length}</strong><span>Not fixed</span></div></div><section className="panel maintenance-board grouped-board">{openItems.length===0?<p className="empty-state">No open maintenance requests.</p>:groups.map(group=>{const first=group[0],resource=resources.find(r=>r.id===first.resource_id),facility=facilities.find(f=>f.id===first.facility_id),open=group.length;return <details className="maintenance-group" key={groupKey(first)}><summary><div><b>{resource?.name??'Resource'} · {first.title}</b><small>{resource?.category??first.kind} · {facility?.name??'Facility'} · {group.length} device{group.length===1?'':'s'}</small></div><span>{open} open</span><i>{group.filter(item=>item.status==='pending').length} pending</i></summary><div className="maintenance-head"><span>REQUEST</span><span>DEVICE</span><span>PRIORITY</span><span>STATUS</span><span>ACTIONS</span></div>{group.map(item=><div className="maintenance-row" key={item.id}><div><b>Report #{item.id}</b><small>{item.kind} · {item.details}</small></div><div><b>{item.asset_identifier??'No serial'}</b><small>{facility?.name}</small></div><span className={'priority '+item.priority}>{item.priority}</span><span className={'request-status '+item.status}>{item.resolution?pretty(item.resolution):pretty(item.status)}</span><div className="maintenance-actions">{item.status==='pending'&&<><button className="reject" onClick={()=>{setRejectionError('');setRejecting(item)}}>Reject</button><button className="approve" onClick={()=>void approve(item)}>Approve</button></>}{item.status==='approved'&&<button className="assign" onClick={()=>setAssign(item)}>Assign maintainer</button>}{!['completed','rejected'].includes(item.status)&&<button className="outsourced" onClick={()=>setOutsourced(item)}>Record outsourced fix</button>}<button className="history" onClick={()=>showHistory(item)}>History</button></div></div>)}</details>})}</section></>}{assign&&<div className="modal-backdrop"><div className="modal"><p className="eyebrow">ASSIGN MAINTAINER</p><h2>{assign.title}</h2><label>Maintainer<select value={tech} onChange={e=>setTech(e.target.value)}><option value="">Choose maintainer</option>{maintainers.map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select></label><div className="modal-actions"><button className="secondary" onClick={()=>setAssign(null)}>Cancel</button><button className="primary" disabled={!tech} onClick={doAssign}>Assign task</button></div></div></div>}{outsourced&&<div className="modal-backdrop"><form className="modal" onSubmit={saveOutsourced}><p className="eyebrow">OUTSOURCED MAINTENANCE</p><h2>{outsourced.asset_identifier??outsourced.title}</h2><p className="confirm-copy">Use this when the person who fixed it is not registered in LWMS.</p><label>Result<select name="resolution"><option value="fixed">Fixed</option><option value="not_fixed">Not fixed</option></select></label><label>Cost<input name="cost" type="number" min="0" defaultValue="0"/></label><label>Repair details or reason it could not be fixed<textarea name="notes" minLength={2} required placeholder="Record what was repaired or why the repair could not be completed."/></label><div className="modal-actions"><button type="button" className="secondary" onClick={()=>setOutsourced(null)}>Cancel</button><button className="primary">Save maintenance history</button></div></form></div>}{rejecting&&<div className="modal-backdrop"><form className="modal" onSubmit={reject}><h2>Reject report #{rejecting.id}?</h2><label>Reason for rejection<textarea name="notes" minLength={2} required/></label>{rejectionError&&<p className="form-message" role="alert">{rejectionError}</p>}<div className="modal-actions"><button type="button" className="secondary" onClick={()=>setRejecting(null)}>Cancel</button><button className="danger" disabled={closing}>Reject request</button></div></form></div>}{history&&<div className="modal-backdrop"><div className="modal history-modal"><button className="modal-close" onClick={()=>setHistory(null)}>×</button><p className="eyebrow">MAINTENANCE HISTORY</p><h2>{history.item.asset_identifier??history.item.title}</h2><div className="history-list">{history.rows.map(row=><div key={row.id}><i/><section><b>{row.action.replaceAll('_',' ')}</b><small>{row.actor_name} · {row.from_status??'new'} → {row.to_status}</small><p>{row.notes}</p></section></div>)}</div></div></div>}</div>
}

