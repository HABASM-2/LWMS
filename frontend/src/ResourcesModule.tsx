import { useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './lib/api'
import type { Page } from './lib/api'
import { ResourceHistoryList } from './ResourceHandoverPanel'
import './facility-actions.css'
import './facility-manager.css'

type Facility = { id: number; name: string }
type Asset = { id: number; identifier: string; status: string }
type Resource = { id: number; name: string; category: string; quantity: number; facility_id: number; assets: Asset[]; review_status:string; review_notes:string|null; revision:number; submitted_by_name:string; added_by_name:string; reviewed_by_name:string|null; has_accepted_version:boolean; acceptance_required:boolean; pending_change_summary:string }
type HistoryEvent={id:number;action:string;revision:number;notes:string|null;actor_name:string;created_at:string;before_snapshot:Record<string,unknown>|null;after_snapshot:Record<string,unknown>|null}
const PAGE_SIZE = 10
const MAX_SERIALS = 50

export function ResourcesModule() {
  const [facilities, setFacilities] = useState<Facility[]>([])
  const [resources, setResources] = useState<Resource[]>([])
  const [facilityId, setFacilityId] = useState('')
  const [editing, setEditing] = useState<Resource | null>(null)
  const [deleting, setDeleting] = useState<Resource | null>(null)
  const [history,setHistory]=useState<{resource:Resource;events:HistoryEvent[]}|null>(null)
  const [action,setAction]=useState<{resource:Resource;kind:'resubmit'|'restore'}|null>(null)
  const [notice, setNotice] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [quantity, setQuantity] = useState(1)
  const [identifiers, setIdentifiers] = useState<string[]>([])
  const [trackSerials, setTrackSerials] = useState(false)
  const lockedCount = editing?.has_accepted_version ? editing.assets.length : 0
  const minimumQuantity = editing?.has_accepted_version ? Math.max(editing.quantity, lockedCount, 1) : 1
  const maximumSerials = Math.max(MAX_SERIALS, editing?.assets.length ?? 0)

  const load = async () => {
    setFacilities((await api<Page<Facility>>('/facilities')).data)
    setResources((await api<{ data: Resource[] }>('/facility-resources')).data)
  }

  useEffect(() => { void load() }, [])
  useEffect(() => { setPage(1) }, [facilityId, search])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const values = {
      name: data.get('name'),
      category: data.get('category'),
      quantity,
      asset_identifiers: trackSerials ? identifiers : [],
    }
    try {
      await api(editing ? `/facility-resources/${editing.id}` : '/facility-resources', {
        method: editing ? 'PATCH' : 'POST',
        body: JSON.stringify(editing ? values : { ...values, facility_id: Number(facilityId), properties: {} }),
      })
      setEditing(null)
      setQuantity(1)
      setIdentifiers([])
      setTrackSerials(false)
      form.reset()
      await load()
      setNotice(editing ? 'Resource updated and sent for assistant review.' : 'Resource recorded and sent for assistant review.')
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Unable to save resource')
    }
  }

  async function confirmDelete() {
    if (!deleting) return
    try {
      await api(`/facility-resources/${deleting.id}`, { method: 'DELETE' })
      if (editing?.id === deleting.id) setEditing(null)
      setDeleting(null)
      await load()
      setNotice('Resource deleted successfully.')
    } catch (error) {
      setDeleting(null)
      setNotice(error instanceof Error ? error.message : 'Unable to delete resource')
    }
  }
  async function showHistory(resource:Resource){setHistory({resource,events:(await api<{data:HistoryEvent[]}>(`/facility-resources/${resource.id}/history`)).data})}
  async function submitAction(event:FormEvent<HTMLFormElement>){event.preventDefault();if(!action)return;const notes=new FormData(event.currentTarget).get('notes');try{await api(`/facility-resources/${action.resource.id}/${action.kind}`,{method:'POST',body:JSON.stringify({notes})});const kind=action.kind;setAction(null);await load();setNotice(kind==='restore'?'Last accepted version restored and sent for review.':'Resource sent to the assistant again.')}catch(error){setNotice(error instanceof Error?error.message:'Unable to complete action')}}

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    return resources.filter(resource => resource.facility_id === Number(facilityId) && (!query || `${resource.name} ${resource.category}`.toLowerCase().includes(query)))
  }, [resources, facilityId, search])
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const visible = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)
  function changeQuantity(value: number) {
    const next = Math.max(minimumQuantity, trackSerials ? Math.min(maximumSerials, value || 1) : value || 1)
    setQuantity(next)
    if (trackSerials) setIdentifiers(current => Array.from({ length: next }, (_, index) => current[index] ?? ''))
  }
  function changeSerialTracking(enabled: boolean) {
    setTrackSerials(enabled)
    if (!enabled) return
    const next = Math.min(quantity, maximumSerials)
    setQuantity(next)
    setIdentifiers(current => Array.from({ length: next }, (_, index) => current[index] ?? ''))
  }
  function beginEdit(resource: Resource) {
    const serials = resource.assets.map(asset => asset.identifier)
    setFacilityId(String(resource.facility_id)); setEditing(resource)
    setQuantity(Math.max(resource.quantity, serials.length, 1))
    setTrackSerials(serials.length > 0)
    setIdentifiers(Array.from({length:serials.length?Math.max(resource.quantity,serials.length):0},(_,index)=>serials[index]??''))
  }
  function cancelEdit() { setEditing(null); setQuantity(1); setIdentifiers([]); setTrackSerials(false) }

  return <div className="admin-module">
    <div className="module-grid">
      <section className="panel form-panel">
        <h3>{editing ? editing.has_accepted_version ? 'Add units to accepted resource' : 'Edit resource' : 'Add a resource'}</h3>
        <form onSubmit={save} key={editing?.id ?? 'new'}>
          <label>Facility<select value={facilityId} onChange={event => setFacilityId(event.target.value)} disabled={!!editing} required><option value="">Choose facility</option>{facilities.map(facility => <option value={facility.id} key={facility.id}>{facility.name}</option>)}</select></label>
          <label>Name<input name="name" defaultValue={editing?.name} readOnly={!!editing?.has_accepted_version} required /></label>
          <label>Category<input name="category" defaultValue={editing?.category} readOnly={!!editing?.has_accepted_version} required /></label>
          <label className="resource-tracking-choice"><input type="checkbox" checked={!trackSerials} disabled={editing?.has_accepted_version} onChange={event=>changeSerialTracking(!event.target.checked)} /> No serial numbers</label>
          <label>Quantity<input name="quantity" type="number" min={minimumQuantity} max={trackSerials?maximumSerials:undefined} value={quantity} onChange={event => changeQuantity(Number(event.target.value))} required /></label>
          {editing?.has_accepted_version&&<p className="form-hint">{trackSerials?'Accepted serial numbers are locked. Add identifiers for newly received units.':'Increase the quantity to submit more units for review.'}</p>}
          {trackSerials&&<fieldset className="asset-identifiers"><legend>Serial or unique asset numbers</legend><p>Enter one unique number per unit. New resources can have up to {MAX_SERIALS} serial numbers.</p>{identifiers.map((identifier,index)=><label key={index} className={index<lockedCount?'locked-asset':''}><span>{index<lockedCount?'Accepted':'New'} unit {index+1}</span><input value={identifier} readOnly={index<lockedCount} onChange={event=>setIdentifiers(values=>values.map((value,itemIndex)=>itemIndex===index?event.target.value:value))} placeholder={`e.g. ${editing?'ASSET':'LAB-EQP'}-${String(index+1).padStart(3,'0')}`} maxLength={120} required /></label>)}</fieldset>}
          <div className="form-actions"><button className="primary">{editing ? editing.has_accepted_version ? 'Submit added units' : 'Update resource' : 'Save resource'}</button>{editing && <button type="button" className="secondary" onClick={cancelEdit}>Cancel</button>}</div>
        </form>
        {notice && <div className="form-message">{notice}<button type="button" onClick={() => setNotice('')}>×</button></div>}
      </section>
      <section className="panel list-panel">
        <div className="panel-title"><div><h3>Recorded resources</h3><p>{filtered.length} matching records</p></div></div>
        {facilityId && <div className="facility-tools"><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search name or category…" /></div>}
        {!facilityId ? <p className="form-hint">Select a facility to view its resources.</p> : visible.length === 0 ? <p className="empty-state">No resources match this search.</p> : visible.map(resource => <div className="table-row resource-record" key={resource.id}><div><div className="resource-title-line"><b>{resource.name}</b><span className={'handover-status '+resource.review_status}>{resource.review_status} · R{resource.revision}</span></div><small>{resource.category} · {resource.quantity} {resource.assets.length?'serialized':'quantity-only'} unit{resource.quantity===1?'':'s'} · Added by {resource.added_by_name}</small>{resource.acceptance_required&&<small className="review-note">Pending version change: {resource.pending_change_summary}</small>}<div className="serial-preview">{resource.assets.slice(0,3).map(asset=><span key={asset.id}>{asset.identifier}</span>)}{resource.assets.length>3&&<em>+{resource.assets.length-3} more</em>}</div>{resource.review_notes&&<small className="review-note">Review: {resource.review_notes}</small>}</div><span className="resource-actions"><button type="button" onClick={()=>showHistory(resource)}>History</button>{resource.review_status==='rejected'&&<button type="button" onClick={()=>setAction({resource,kind:'resubmit'})}>Resend</button>}{resource.has_accepted_version&&resource.review_status!=='accepted'&&<button type="button" onClick={()=>setAction({resource,kind:'restore'})}>Restore accepted</button>}<button type="button" onClick={() => beginEdit(resource)}>{resource.has_accepted_version?'Add units':'Edit'}</button></span></div>)}
        {facilityId && <div className="pagination"><span>Page {page} of {pages}</span><div><button type="button" disabled={page === 1} onClick={() => setPage(value => value - 1)}>Previous</button><button type="button" disabled={page === pages} onClick={() => setPage(value => value + 1)}>Next</button></div></div>}
      </section>
    </div>
    {deleting && <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="delete-resource-title"><div className="modal"><p className="eyebrow">ARCHIVE RESOURCE</p><h2 id="delete-resource-title">Remove {deleting.name}?</h2><p className="confirm-copy">It will disappear from active inventory, while its complete audit and operational history remains preserved.</p><div className="modal-actions"><button type="button" className="secondary" onClick={() => setDeleting(null)}>Keep resource</button><button type="button" className="primary danger" onClick={confirmDelete}>Archive resource</button></div></div></div>}
    {action&&<div className="modal-backdrop"><form className="modal" onSubmit={submitAction}><p className="eyebrow">{action.kind==='restore'?'RESTORE ACCEPTED VERSION':'RESEND HANDOVER'}</p><h2>{action.resource.name}</h2><p className="confirm-copy">{action.kind==='restore'?'The last version accepted by the assistant will replace the current details and require acceptance again.':'Send the corrected resource back to the assigned assistant as a new revision.'}</p><label>Action note<textarea name="notes" minLength={3} required/></label><div className="modal-actions"><button type="button" className="secondary" onClick={()=>setAction(null)}>Cancel</button><button className="primary">{action.kind==='restore'?'Restore & send':'Resend resource'}</button></div></form></div>}
    {history&&<div className="modal-backdrop"><div className="modal handover-history"><button className="modal-close" onClick={()=>setHistory(null)}>×</button><p className="eyebrow">VERSIONED RESOURCE HISTORY</p><h2>{history.resource.name}</h2><ResourceHistoryList events={history.events}/></div></div>}
  </div>
}
