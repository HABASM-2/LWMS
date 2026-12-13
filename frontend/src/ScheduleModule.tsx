import { useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './lib/api'
import type { Page } from './lib/api'
import type { SessionUser } from './RoleModules'
import './scheduling.css'
import './schedule-refinements.css'

type Facility={id:number;name:string;kind:string;location:string}
type Project={id:number;title:string;approval_status:string;facility_id:number|null}
type Schedule={id:number;title:string;schedule_type:'class'|'project';facility_id:number;facility_name:string;instructor_id:number|null;instructor_name:string|null;student_group:string|null;project_id:number|null;project_title:string|null;notes:string|null;schedule_days:number[];period_start:string;period_end:string;time_from:string;time_to:string;start_at:string;end_at:string;schedule_state:'active'|'upcoming'|'archived';is_archived:boolean}
const DAY_NAMES=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday']
const DAY_SHORT=['Mon','Tue','Wed','Thu','Fri','Sat','Sun']
const duration=(start:string,end:string)=>{const minutes=Math.round((new Date(end).getTime()-new Date(start).getTime())/60000),hours=Math.floor(minutes/60),rest=minutes%60;return`${hours?`${hours}h `:''}${rest?`${rest}m`:''}`.trim()}
const activeFacilityIds=(user:SessionUser)=>new Set(user.assigned_facility_ids?.length?user.assigned_facility_ids:(user.assigned_facility_id?[user.assigned_facility_id]:[]))

function SchedulePrint({items,title,scope}:{items:Schedule[];title:string;scope:string}) {
  const rows=[...items].sort((a,b)=>(a.facility_name??'').localeCompare(b.facility_name??'')
    ||a.period_start.localeCompare(b.period_start)||a.time_from.localeCompare(b.time_from)||a.title.localeCompare(b.title))
  return <section className="schedule-print-document" aria-label="Printable schedule">
    <header>
      <p>BiT FMIE · Workshops & Labs</p>
      <h1>{title}</h1>
      <p>{scope} · {rows.length} {rows.length===1?'booking':'bookings'}</p>
    </header>
    {rows.length?<table>
      <colgroup><col className="schedule-print-facility"/><col className="schedule-print-booking"/><col className="schedule-print-dates"/><col className="schedule-print-time"/><col className="schedule-print-notes"/></colgroup>
      <thead><tr><th>Facility</th><th>Booking</th><th>Date range</th><th>Days and time</th><th>Notes</th></tr></thead>
      <tbody>{rows.map(item=><tr key={item.id}>
        <td>{item.facility_name||'—'}</td>
        <td><strong>{item.title}</strong>
          {item.student_group&&<span>{item.student_group}</span>}
          {item.instructor_name&&<span>{item.instructor_name}</span>}
          {item.schedule_type==='project'&&<span>Project reservation</span>}
        </td>
        <td>{item.period_start}{item.period_end!==item.period_start&&<span>to {item.period_end}</span>}</td>
        <td>{item.schedule_type==='class'?<>
          {item.schedule_days.map(day=>DAY_SHORT[day]).join(', ')}
          <span>{item.time_from.slice(0,5)}–{item.time_to.slice(0,5)}</span>
        </>:'Full day'}</td>
        <td>{item.notes||'—'}</td>
      </tr>)}</tbody>
    </table>:<p>No bookings match this view.</p>}
  </section>
}

export function ScheduleModule({user,liveRevision}:{user:SessionUser;liveRevision?:string}){
  const admin=user.role_names.some(role=>['coordinator','super_admin'].includes(role))
  const lecturer=!admin&&user.role_names.includes('lecturer')
  const canSchedule=admin||lecturer
  const owner=!canSchedule&&!user.role_names.includes('dean')&&user.role_names.includes('lab_admin')
  const[items,setItems]=useState<Schedule[]>([]),[facilities,setFacilities]=useState<Facility[]>([]),[projects,setProjects]=useState<Project[]>([]),[editing,setEditing]=useState<Schedule|null>(null),[deleting,setDeleting]=useState<Schedule|null>(null),[type,setType]=useState<'class'|'project'>('class'),[title,setTitle]=useState(''),[days,setDays]=useState<number[]>([0]),[facility,setFacility]=useState('all'),[tab,setTab]=useState<'active'|'upcoming'|'archived'>('upcoming'),[page,setPage]=useState(1),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false)
  const load=async()=>{const[s,f,p]=await Promise.all([api<{data:Schedule[]}>('/schedules'),api<Page<Facility>>('/facilities?limit=100'),admin?api<{data:Project[]}>('/projects'):Promise.resolve({data:[]})]);const ids=activeFacilityIds(user);setItems(s.data);setFacilities(owner?f.data.filter(item=>ids.has(item.id)):f.data);setProjects(p.data.filter(project=>project.approval_status==='approved'))}
  useEffect(()=>{void load().catch(error=>setNotice(error.message))},[liveRevision])
  useEffect(()=>{if(editing){setType(editing.schedule_type);setDays(editing.schedule_days);setTitle(editing.title)}else setTitle('')},[editing])
  useEffect(()=>setPage(1),[facility,tab,type])
  const visible=useMemo(()=>items.filter(item=>(facility==='all'||item.facility_id===Number(facility))&&item.schedule_state===tab&&(!admin||item.schedule_type===type)),[items,facility,tab,type,admin])
  const allocatedProjectIds=useMemo(()=>new Set(items.filter(item=>item.schedule_type==='project'&&item.project_id&&item.project_id!==editing?.project_id).map(item=>item.project_id as number)),[items,editing?.project_id])
  const availableProjects=useMemo(()=>projects.filter(project=>!allocatedProjectIds.has(project.id)),[projects,allocatedProjectIds])
  const pages=Math.max(1,Math.ceil(visible.length/5)),paged=visible.slice((page-1)*5,page*5)
  useEffect(()=>{if(page>pages)setPage(pages)},[page,pages])
  const grouped=useMemo(()=>{const groups=new Map<string,Schedule[]>();paged.forEach(item=>{const key=item.schedule_type==='class'?`Weekly · ${item.schedule_days.map(day=>DAY_SHORT[day]).join(', ')}`:`Project period · ${item.period_start} → ${item.period_end}`;groups.set(key,[...(groups.get(key)??[]),item])});return[...groups.entries()]},[paged])
  async function save(event:FormEvent<HTMLFormElement>){event.preventDefault();const form=event.currentTarget,data=new FormData(form);setBusy(true);try{await api(editing?`/schedules/${editing.id}`:'/schedules',{method:editing?'PATCH':'POST',body:JSON.stringify({title:data.get('title'),schedule_type:type,facility_id:Number(data.get('facility_id')),instructor_name:type==='class'?data.get('instructor_name')||null:null,student_group:type==='class'?data.get('student_group'):null,project_id:type==='project'?Number(data.get('project_id')):null,notes:data.get('notes')||null,schedule_days:type==='class'?days:[],period_start:type==='class'?data.get('period_start'):data.get('project_start'),period_end:type==='class'?data.get('period_end'):data.get('project_end'),time_from:type==='class'?data.get('start_time'):null,time_to:type==='class'?data.get('end_time'):null})});setNotice(editing?'Schedule updated immediately.':'Schedule published successfully.');setEditing(null);setType('class');setTitle('');setDays([0]);form.reset();await load()}catch(error){setNotice(error instanceof Error?error.message:'Unable to save schedule')}finally{setBusy(false)}}
  async function remove(){if(!deleting)return;try{await api(`/schedules/${deleting.id}`,{method:'DELETE'});setDeleting(null);await load();setNotice('Schedule removed.')}catch(error){setDeleting(null);setNotice(error instanceof Error?error.message:'Unable to delete schedule')}}
  const calendarTitle=admin?(type==='class'?'Class schedules':'Project schedules'):'Facility schedules'
  const statusLabel=tab==='active'?'Active now':tab==='upcoming'?'Upcoming':'Archive'
  const printScope=facility==='all'?(owner?'Assigned facilities':'All facilities')
    :facilities.find(item=>String(item.id)===facility)?.name??'Selected facility'
  return <div className="schedule-module">
    {owner&&(user.assigned_facilities?.length||user.assigned_facility)&&<div className="owner-schedule-banner"><span>{(user.assigned_facilities?.[0]??user.assigned_facility)?.kind==='laboratory'?'LAB':'WS'}</span><div><small>YOUR ASSIGNED FACILITIES</small><b>{user.assigned_facilities?.length?user.assigned_facilities.map(item=>item.name).join(', '):user.assigned_facility?.name}</b><em>{user.assigned_facilities?.length?user.assigned_facilities.map(item=>item.location).join(' | '):user.assigned_facility?.location}</em></div><strong>{items.filter(item=>item.schedule_state!=='archived').length}<small>current/future periods</small></strong></div>}
    {notice&&<div className="form-message schedule-notice">{notice}<button onClick={()=>setNotice('')}>×</button></div>}
    <div className={canSchedule?'schedule-layout':'schedule-layout viewer'}>
      {canSchedule&&<section className="panel schedule-form"><h3>{editing?'Edit schedule':lecturer?'Schedule a class':'Create schedule'}</h3><form key={editing?.id??'new'} onSubmit={save}>
        {admin&&<div className="schedule-type"><button type="button" className={type==='class'?'active':''} onClick={()=>setType('class')}>Class session</button><button type="button" className={type==='project'?'active':''} onClick={()=>setType('project')}>Approved project</button></div>}
        <label>Schedule title<input name="title" value={title} onChange={event=>setTitle(event.target.value)} placeholder={type==='project'?'Project name fills here automatically':'e.g. Electronics Practical Session'} required/></label>
        <label>Laboratory or workshop<select name="facility_id" defaultValue={editing?.facility_id??''} required><option value="">Choose facility</option>{facilities.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        {type==='class'?<><label>Class / group name<input name="student_group" defaultValue={editing?.student_group??''} placeholder="e.g. ENGR Year 2 — Group A" required/></label>{admin&&<label>Instructor name<input name="instructor_name" defaultValue={editing?.instructor_name??''} placeholder="Type the instructor's full name"/></label>}</>:<label>Approved project<select name="project_id" defaultValue={editing?.project_id??''} onChange={event=>{const project=projects.find(item=>item.id===Number(event.target.value));if(project)setTitle(project.title)}} required><option value="">Choose approved project</option>{availableProjects.map(item=><option key={item.id} value={item.id}>{item.title}</option>)}</select></label>}
        {type==='class'?<><fieldset className="weekday-picker"><legend>Recurring class days</legend><p>Select every weekday on which this class uses the facility.</p><div>{DAY_NAMES.map((name,index)=><button type="button" key={name} aria-label={name} aria-pressed={days.includes(index)} className={days.includes(index)?'selected':''} onClick={()=>setDays(current=>current.includes(index)?current.filter(day=>day!==index):[...current,index].sort())}><b>{DAY_SHORT[index]}</b></button>)}</div></fieldset><div className="schedule-period"><label>Active from<input name="period_start" type="date" defaultValue={editing?.period_start??''} required/></label><label>Active until<input name="period_end" type="date" defaultValue={editing?.period_end??''} required/></label></div><div className="schedule-period"><label>From time<input name="start_time" type="time" defaultValue={editing?.time_from.slice(0,5)??'08:00'} required/></label><label>To time<input name="end_time" type="time" defaultValue={editing?.time_to.slice(0,5)??'10:00'} required/></label></div></>:<><div className="schedule-period"><label>Project start date<input name="project_start" type="date" defaultValue={editing?.period_start??''} required/></label><label>Project end date<input name="project_end" type="date" defaultValue={editing?.period_end??''} required/></label></div></>}
        <label>Notes<textarea name="notes" defaultValue={editing?.notes??''} placeholder="Access instructions or session purpose"/></label>
        <div className="form-actions"><button className="primary" disabled={busy}>{busy?'Saving…':editing?'Update schedule':'Publish schedule'}</button>{editing&&<button className="secondary" type="button" onClick={()=>{setEditing(null);setType('class');setFacility('all')}}>Cancel editing</button>}</div>
      </form></section>}
      <section className="panel calendar-board" aria-label="Facility calendar"><div className="calendar-toolbar"><div><h3>{calendarTitle}</h3><p>{visible.length} {tab==='archived'?'archived':tab==='active'?'active':'upcoming'} {admin?type:'class and project'} bookings</p></div><div className="calendar-actions">{!owner&&<select value={facility} onChange={event=>setFacility(event.target.value)}><option value="all">All facilities</option>{facilities.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select>}<button type="button" className="print-schedule-button" onClick={()=>window.print()}>Print / Save as PDF</button></div></div>
        <div className="schedule-state-tabs"><button className={tab==='active'?'active':''} onClick={()=>setTab('active')}>Active now · {items.filter(item=>item.schedule_state==='active'&&(!admin||item.schedule_type===type)).length}</button><button className={tab==='upcoming'?'active':''} onClick={()=>setTab('upcoming')}>Upcoming · {items.filter(item=>item.schedule_state==='upcoming'&&(!admin||item.schedule_type===type)).length}</button><button className={tab==='archived'?'active':''} onClick={()=>setTab('archived')}>Archive · {items.filter(item=>item.schedule_state==='archived'&&(!admin||item.schedule_type===type)).length}</button></div>
        {grouped.length===0?<p className="empty-state">{tab==='archived'?'No archived schedules.':tab==='active'?'No schedules are active right now.':'No upcoming allocations for this facility.'}</p>:grouped.map(([day,dayItems])=><div className="calendar-day" key={day}><div className="day-label">{day}</div><div>{dayItems.map(item=><article className={'schedule-entry '+item.schedule_state} key={item.id}><time>{item.schedule_type==='class'?<><b>{item.time_from.slice(0,5)}</b><span>to {item.time_to.slice(0,5)}</span><em>{duration(item.start_at,item.end_at)}</em></>:<><b>{item.period_start}</b><span>to {item.period_end}</span><em>date reservation</em></>}</time><i className={item.schedule_type}/><div><div className="entry-title"><b>{item.title}</b><span>{item.schedule_type}</span><span className={'schedule-state '+item.schedule_state}>{item.schedule_state==='archived'?'archive':item.schedule_state==='active'?'active now':'upcoming'}</span></div><p>{item.facility_name}</p><small>{item.schedule_type==='class'?`${item.student_group} · ${item.schedule_days.map(value=>DAY_SHORT[value]).join(', ')} · ${item.period_start} → ${item.period_end}`:`${item.project_title} · ${item.period_start} → ${item.period_end}`}{item.instructor_name?` · ${item.instructor_name}`:''}</small></div>{(admin||(lecturer&&item.schedule_type==='class'&&item.instructor_id===user.id))&&<div className="entry-actions"><button onClick={()=>{setEditing(item);setFacility(String(item.facility_id))}}>Edit</button><button onClick={()=>setDeleting(item)}>Delete</button></div>}</article>)}</div></div>)}
        {visible.length>0&&<div className="pagination schedule-pagination"><span>{visible.length} schedules · Page {page} of {pages}</span><div><button type="button" disabled={page===1} onClick={()=>setPage(value=>value-1)}>Previous</button><button type="button" disabled={page===pages} onClick={()=>setPage(value=>value+1)}>Next</button></div></div>}
      </section>
    </div>
    <SchedulePrint items={visible} title={calendarTitle} scope={`${printScope} · ${statusLabel}`}/>
    {deleting&&<div className="modal-backdrop"><div className="modal"><p className="eyebrow">REMOVE SCHEDULE</p><h2>Delete {deleting.title}?</h2><p className="confirm-copy">This time period will become available for another booking.</p><div className="modal-actions"><button className="secondary" onClick={()=>setDeleting(null)}>Keep schedule</button><button className="primary danger" onClick={remove}>Delete schedule</button></div></div></div>}
  </div>
}
