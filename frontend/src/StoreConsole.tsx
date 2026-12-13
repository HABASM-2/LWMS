import {useEffect,useRef,useState} from 'react'
import type {FormEvent} from 'react'
import {api} from './lib/api'
import {StoreFileInput, StoreRequestFiles} from './StoreFilePreviews'
import {StoreBadge,storeCount,StoreLiveStatus} from './StoreLive'
import type {StoreLiveState} from './StoreLive'
import {StorePersonalSignatureSettings, StoreSignatureChoice, useStorePersonalSignature} from './StorePersonalSignature'
import {StoreRequestPager, StoreRequestTabs, useStoreRequestQueue} from './StoreRequestQueue'
import {StoreReport} from './StoreReport'
import {prepareAuthorizationImage, readFileBase64} from './lib/storeSignature'
import {DeanAuthorizationMarks} from './DeanAuthorizationMarks'
import {UsersManager} from './UsersManager'
import type {SessionUser} from './RoleModules'
import './store.css'

type Store={id:number;name:string;location:string;description:string|null;manager_id:number|null;manager_name:string|null;review_status:string;revision:number;accepted_at:string|null}
type Item={id:number;name:string;category:string;kind:'consumable'|'durable';unit:string}
type Lot={id:number;store_id:number;store_name:string;item:Item;quantity:number;available:number;status:string;purchase_reference:string;supplier:string|null;received_by:string;received_by_id:number;accepted_by:string|null;rejection_reason:string|null;created_at:string}
type Request={id:number;reference:string;store_id:number;store_name:string;chair_id:number|null;chair_name:string|null;issued_by:string|null;assigned_manager_id:number|null;assigned_manager_name:string|null;authorized_by:string|null;requester_name:string;requester_contact:string;requester_position:string;department:string;purpose:string;kind:'consumable'|'durable';status:string;created_at:string;issued_at:string|null;due_at:string|null;notes:string|null;has_signed_document:boolean;lines:(Item&{quantity:number;returned:number})[];events:{action:string;actor:string;notes:string|null;created_at:string}[]}
type Manager={id:number;full_name:string;email:string}
const stages:Record<string,string>={chair_review:'Chair review',dean_review:'Dean review',coordinator_review:'Store controller review',workshop_review:'Store review',ready:'Sent to store man',issued:'Issued',borrowed:'Borrowed',returned:'Returned',rejected:'Rejected'}
const stamp=(value:string|null)=>value?new Date(value).toLocaleString():''
const has=(user:SessionUser,...names:string[])=>names.some(name=>user.role_names.includes(name))

function groupStockLots(lots: Lot[]) {
  const groups = new Map<string, {key:string;item:Item;storeId:number;storeName:string;deliveries:Lot[];available:number;pending:number}>()
  for (const lot of lots) {
    const key = `${lot.store_id}:${lot.item.id}`
    const group = groups.get(key) ?? {key,item:lot.item,storeId:lot.store_id,storeName:lot.store_name,deliveries:[],available:0,pending:0}
    group.deliveries.push(lot)
    if (lot.status === 'accepted') group.available += lot.available
    if (lot.status === 'pending' || lot.status === 'pending_approval') group.pending++
    groups.set(key,group)
  }
  return [...groups.values()].sort((a,b)=>a.item.name.localeCompare(b.item.name)||a.storeName.localeCompare(b.storeName))
}

const deliveryStatus:Record<string,string>={accepted:'Accepted',pending:'Awaiting stock check',pending_approval:'Awaiting approval',rejected:'Rejected'}


function StockEntryForm({items,busy,needsApproval,onNew,onDelivery}:{
  items:Item[];busy:boolean;needsApproval:boolean;
  onNew:(event:FormEvent<HTMLFormElement>)=>void;
  onDelivery:(event:FormEvent<HTMLFormElement>,itemId:number)=>void;
}){
  const [itemId,setItemId]=useState('')
  const item=items.find(row=>String(row.id)===itemId)
  return <form className="store-form" onSubmit={event=>item?onDelivery(event,item.id):onNew(event)}>
    <label>Material<select value={itemId} onChange={event=>setItemId(event.target.value)}>
      <option value="">Record a new material</option>
      {items.map(row=><option value={row.id} key={row.id}>{row.name} · {row.category} · {row.unit} ({row.kind})</option>)}
    </select></label>
    <div className="store-fields">
      {item?<p>{item.category} · {item.kind==='consumable'?'Consumable':'Durable'} · {item.unit}</p>:<>
        <label>Material name<input name="name" minLength={2} maxLength={150} required/></label>
        <label>Category<input name="category" minLength={2} maxLength={80} required/></label>
        <label>Type<select name="kind"><option value="consumable">Consumable · አላቂ</option><option value="durable">Durable · ቋሚ</option></select></label>
        <label>Unit<input name="unit" defaultValue="each" maxLength={40} required/></label>
      </>}
      <label>{item?`Quantity (${item.unit})`:'Quantity'}<input name="quantity" type="number" min="1" required/></label>
      <label>Purchase reference<input name="purchase_reference" minLength={2} maxLength={120} required/></label>
      <label>Supplier<input name="supplier" maxLength={150}/></label>
    </div>
    <button disabled={busy}>{needsApproval?'Submit for approval':item?'Record delivery':'Record material'}</button>
  </form>
}

export function StoreConsole({user,live}:{user:SessionUser;live:StoreLiveState}){
  const[tab,setTab]=useState<'stores'|'stock'|'approvals'|'requests'|'loans'|'report'|'controllers'>('report')
  const[stores,setStores]=useState<Store[]>([]),[storeId,setStoreId]=useState('all'),[lots,setLots]=useState<Lot[]>([]),[items,setItems]=useState<Item[]>([])
  const newCount=storeCount(live.summary?.new_requests,storeId)
  const approvalCount=storeCount(live.summary?.stock_approvals,storeId)
  const liveRevision=live.summary&&`${live.summary.revision}:${newCount}:${approvalCount}`
  const queue=useStoreRequestQueue<Request>(storeId,tab==='requests',liveRevision)
  const[managers,setManagers]=useState<Manager[]>([])
  const[overdueCount,setOverdueCount]=useState(0)
  const[loans,setLoans]=useState<Request[]>([]),[loanTotal,setLoanTotal]=useState(0),[loanPage,setLoanPage]=useState(0),[loanStatus,setLoanStatus]=useState<'active'|'overdue'|'returned'|'all'>('active')
  const[openRequest,setOpenRequest]=useState<number|null>(null),[openStore,setOpenStore]=useState<number|null>(null),[history,setHistory]=useState<Record<number,{action:string;actor:string;notes:string|null;created_at:string}[]>>({})
  const[assignments,setAssignments]=useState<Record<number,string>>({}),[checkedLots,setCheckedLots]=useState<Record<number,number[]>>({}),[discrepancies,setDiscrepancies]=useState<Record<number,string>>({}),[notes,setNotes]=useState(''),[returnQty,setReturnQty]=useState<Record<number,number>>({})
  const[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const[issueError,setIssueError]=useState('')
  const loadVersion=useRef(0)
  const signatureInput=useRef<HTMLInputElement>(null)
  const chairUseSaved=useRef<HTMLInputElement>(null)
  const chairSignature=useStorePersonalSignature('chair',has(user,'chair'))
  const managerSignature=useStorePersonalSignature('store_manager',has(user,'store_manager'))
  const controlsStore=has(user,'store_controller','super_admin'),manager=has(user,'store_manager')
  const selected=stores.find(row=>String(row.id)===storeId)
  const isAssigned=selected?.manager_id===user.id&&manager
  const canRecord=isAssigned?selected?.review_status==='accepted':controlsStore
  const needsApproval=isAssigned
  const pendingApprovals=lots.filter(lot=>lot.status==='pending_approval'&&(storeId==='all'||String(lot.store_id)===storeId))
  async function load(){
    const version=++loadVersion.current
    try{
    const list=await api<Store[]>('/store/stores')
    if(version!==loadVersion.current)return
    setStores(list)
    const id=storeId==='all'||list.some(row=>String(row.id)===storeId)?storeId:'all'
    if(id!==storeId)setStoreId(id)
    const[deliveries,overdue,managerRows,loanRows,catalog]=await Promise.all([
      api<Lot[]>('/store/lots'),
      loanStatus==='overdue'?Promise.resolve(null):api<{meta:{total:number}}>(`/store/loans?status=overdue&limit=1${id==='all'?'':`&store_id=${id}`}`),
      controlsStore?api<Manager[]>('/store/managers'):Promise.resolve([] as Manager[]),
      api<{data:Request[];meta:{total:number}}>(`/store/loans?${new URLSearchParams({status:loanStatus,skip:String(loanPage*25),limit:'25',...id!=='all'?{store_id:id}:{}})}`),
      tab==='stock'&&(controlsStore||manager)?api<Item[]>('/store/items'):Promise.resolve([] as Item[]),
    ])
    if(version!==loadVersion.current)return
    if(tab==='stock')setItems(catalog)
    setLots(deliveries);setOverdueCount(overdue?.meta.total??loanRows.meta.total);setManagers(managerRows);setLoans(loanRows.data);setLoanTotal(loanRows.meta.total)
  }catch(value){if(version===loadVersion.current)setError(value instanceof Error?value.message:'Unable to load the store')}}
  useEffect(()=>{void load()},[storeId,loanPage,loanStatus,tab,liveRevision])
  async function action(path:string,body:unknown){setBusy(true);setError('');setNotice('');try{await api(path,{method:'POST',body:JSON.stringify(body)});setNotice('Saved and recorded in store history.');queue.refresh();await load();return true}catch(value){setError(value instanceof Error?value.message:'Action failed');return false}finally{setBusy(false)}}
  async function createStore(e:FormEvent<HTMLFormElement>){e.preventDefault();const form=e.currentTarget,d=new FormData(form);setBusy(true);setError('');try{const row=await api<Store>('/store/stores',{method:'POST',body:JSON.stringify({name:d.get('name'),location:d.get('location'),description:d.get('description')})});form.reset();setStoreId(String(row.id));setNotice('Store created. Assign a store manager or enter opening stock.')}catch(value){setError(value instanceof Error?value.message:'Could not create store')}finally{setBusy(false)}}
  async function recordMaterial(e:FormEvent<HTMLFormElement>){e.preventDefault();const form=e.currentTarget,d=new FormData(form);if(await action(`/store/stores/${storeId}/materials`,{name:d.get('name'),category:d.get('category'),kind:d.get('kind'),unit:d.get('unit'),quantity:Number(d.get('quantity')),purchase_reference:d.get('purchase_reference'),supplier:d.get('supplier')})){form.reset();setNotice(needsApproval?'Stock entry submitted for approval.':'Material recorded for handover.')}}
  async function createLot(event:FormEvent<HTMLFormElement>, stockStoreId:number, itemId:number, requiresApproval:boolean){
    event.preventDefault()
    const form=event.currentTarget,data=new FormData(form)
    if(await action('/store/lots',{
      store_id:stockStoreId,item_id:itemId,quantity:Number(data.get('quantity')),
      purchase_reference:data.get('purchase_reference'),supplier:data.get('supplier'),
    })){
      form.reset()
      setNotice(requiresApproval?'Delivery submitted for approval.':'Delivery recorded for checking.')
    }
  }
  async function decide(request:Request,role:'chair'|'dean'|'coordinator',approve:boolean){
    setBusy(true)
    try {
      const signature_base64=role==='chair'?await prepareAuthorizationImage(signatureInput.current?.files?.[0]??null,'signature'):undefined
      if(await action(`/store/requests/${request.id}/${role}`,{approve,notes:notes||null,signature_base64,use_saved_signature:role==='chair'&&!!chairUseSaved.current?.checked})){
        if(signature_base64)chairSignature.refresh()
        setNotes('')
      }
    } catch(value) {
      setError(value instanceof Error?value.message:'Could not read the signature.')
    } finally {
      setBusy(false)
    }
  }
  async function issue(event:FormEvent<HTMLFormElement>,request:Request){
    event.preventDefault()
    const form=new FormData(event.currentTarget)
    const dueDate=String(form.get('due_at')??'')
    setBusy(true)
    setIssueError('')
    setNotice('')
    try {
      const signature_base64=await prepareAuthorizationImage(form.get('signature'),'signature')
      const file=form.get('document')
      let signed_document
      if(file instanceof File&&file.name){
        if(!file.size||file.size>5_000_000)throw new Error('Choose a signed form of 5 MB or smaller.')
        signed_document={filename:file.name,content_base64:await readFileBase64(file)}
      }
      await api(`/store/requests/${request.id}/issue`,{method:'POST',body:JSON.stringify({
        borrower_verified:form.get('borrower_verified')==='on',
        due_at:dueDate?new Date(dueDate).toISOString():null,
        notes:String(form.get('notes')??'').trim()||null,
        signature_base64,signed_document,use_saved_signature:form.get('use_saved_signature')==='on',
      })})
      setNotice(request.kind==='consumable'?'Materials issued. Open Previous requests to view the record.':'Loan recorded.')
      setOpenRequest(null)
      if(signature_base64)managerSignature.refresh()
      queue.refresh()
      await load()
    } catch(value) {
      setIssueError(value instanceof Error?value.message:'Could not issue the materials.')
    } finally {
      setBusy(false)
    }
  }
  async function returned(request:Request,line:Item&{quantity:number;returned:number}){const quantity=returnQty[line.id]||0;if(quantity<1||quantity>line.quantity-line.returned){setError('Enter a valid return quantity');return}await action(`/store/requests/${request.id}/return`,{item_id:line.id,quantity,notes:notes||null})}
  async function toggleHistory(id:number){if(openStore===id){setOpenStore(null);return}setOpenStore(id);try{setHistory({...history,[id]:await api(`/store/stores/${id}/history`)})}catch(value){setError(value instanceof Error?value.message:'Unable to load history')}}
  function toggleChecked(storeId:number,lotId:number){setCheckedLots(current=>{const values=current[storeId]||[];return {...current,[storeId]:values.includes(lotId)?values.filter(id=>id!==lotId):[...values,lotId]}})}
  const localItems=lots.filter(lot=>lot.store_id===selected?.id&&lot.status!=='rejected')
  const localNames=new Set(localItems.map(lot=>lot.item.name.toLowerCase()))
  const localIds=new Set(localItems.map(lot=>lot.item.id))
  const availableItems=items.filter(item=>localIds.has(item.id)||!localNames.has(item.name.toLowerCase()))
  const stockGroups=tab==='stock'?groupStockLots(lots.filter(lot=>storeId==='all'||String(lot.store_id)===storeId)):[]
  return <div className="store-page"><div className="store-intro"><a href="/store/request" target="_blank" rel="noreferrer">Public request form</a></div>
    {tab!=='controllers'&&<div className="store-toolbar"><label>Store<select value={storeId} onChange={e=>{setStoreId(e.target.value);queue.resetPages();setOpenRequest(null);setLoanPage(0)}}><option value="all">{manager&&!controlsStore&&!has(user,'dean')?'All assigned stores':'All stores'}</option>{stores.map(row=><option key={row.id} value={row.id}>{row.name}</option>)}</select></label>{selected&&<span>{selected.location} · {selected.manager_name||'No store man assigned'}</span>}</div>}
    <div className="store-tabs" role="tablist">{(['stores','stock','approvals','requests','loans','report','controllers'] as const).filter(name=>(name!=='approvals'||controlsStore)&&(name!=='controllers'||has(user,'dean'))).map(name=><button key={name} role="tab" aria-selected={tab===name} className={tab===name?'active':''} onClick={()=>setTab(name)}>{name==='loans'?`Loans${overdueCount?` · ${overdueCount} overdue`:''}`:name[0].toUpperCase()+name.slice(1)}{name==='requests'&&<StoreBadge count={newCount} label="new requests"/>}{name==='approvals'&&<StoreBadge count={approvalCount} label="stock entries to approve"/>}</button>)}</div>
    <StoreLiveStatus status={live.status} count={newCount}/>
    {error&&<p className="store-error" role="alert">{error}</p>}{notice&&<p className="store-notice">{notice}</p>}
    {tab==='controllers'&&has(user,'dean')&&<UsersManager controllerRole="store_controller"/>}
    {tab==='stores'&&<section>
      {controlsStore&&<form className="store-form" onSubmit={createStore}><h3>Create a store</h3><div className="store-fields"><label>Store name<input name="name" required/></label><label>Location<input name="location" required/></label><label>Description<input name="description"/></label></div><button disabled={busy}>Create store</button></form>}
      {stores.length===0&&<p className="store-empty">No store is assigned yet.</p>}
      <div className="store-list">{stores.filter(row=>!selected||row.id===selected.id).map(row=>{const canReview=manager&&row.manager_id===user.id&&row.review_status==='pending';const recorded=lots.filter(lot=>lot.store_id===row.id&&['accepted','pending'].includes(lot.status));const checked=checkedLots[row.id]||[];return <article className="store-stock-row" key={row.id}>
        <div className="store-handover-content"><b>{row.name}</b><small>{row.location} · {row.manager_name||'Unassigned'} · Revision {row.revision} · {row.review_status}</small>{row.description&&<small>{row.description}</small>}
          {canReview&&(recorded.length===0?<small>This handover has no stock to count.</small>:<div className="store-handover-list">{recorded.map(lot=><label key={lot.id}><input type="checkbox" checked={checked.includes(lot.id)} onChange={()=>toggleChecked(row.id,lot.id)}/><span><strong>{lot.item.name}</strong><small>Check {lot.status==='pending'?lot.quantity:lot.available} {lot.item.unit} on hand · {lot.item.kind} · {lot.purchase_reference} · {lot.status==='pending_approval'?'Awaiting approval':lot.status}</small></span></label>)}</div>)}
          {canReview&&<label className="store-discrepancy">Discrepancy note<input value={discrepancies[row.id]||''} onChange={e=>setDiscrepancies({...discrepancies,[row.id]:e.target.value})} placeholder="Describe any quantity or condition mismatch"/></label>}
          {openStore===row.id&&<div className="store-history-list">{(history[row.id]||[]).map((entry,index)=><p key={index}>{stamp(entry.created_at)} · {entry.actor} · {entry.action.replaceAll('_',' ')}{entry.notes?` · ${entry.notes}`:''}</p>)}</div>}
        </div><div className="store-actions">{controlsStore&&<><select aria-label={`Store man for ${row.name}`} value={assignments[row.id]??''} onChange={e=>setAssignments({...assignments,[row.id]:e.target.value})}><option value="">Choose store man</option>{managers.map(person=><option key={person.id} value={person.id}>{person.full_name}</option>)}</select><button disabled={busy||!assignments[row.id]||row.review_status==='pending'} onClick={()=>void action(`/store/stores/${row.id}/assign`,{manager_id:Number(assignments[row.id])})}>Assign</button></>}
          {canReview&&<><button disabled={busy||checked.length!==recorded.length} onClick={()=>void action(`/store/stores/${row.id}/review`,{accepted:true,checked_lot_ids:checked})}>Accept handover</button><button disabled={busy||!discrepancies[row.id]?.trim()} onClick={()=>void action(`/store/stores/${row.id}/review`,{accepted:false,notes:discrepancies[row.id]})}>Report discrepancy</button></>}
          <button type="button" onClick={()=>void toggleHistory(row.id)}>History</button></div>
      </article>})}</div>
    </section>}
    {tab==='stock'&&<section key={storeId}>{(controlsStore||manager)&&!selected&&<p className="store-hint">Select a store to record stock.</p>}{isAssigned&&!canRecord&&<p className="store-hint">Accept the handover under Stores to enter stock.</p>}{selected&&canRecord&&<details className="store-add-material">
      <summary>Record stock</summary>
      <StockEntryForm items={availableItems} busy={busy} needsApproval={needsApproval}
        onNew={event=>void recordMaterial(event)}
        onDelivery={(event,itemId)=>void createLot(event,selected.id,itemId,needsApproval)}/>
    </details>}
      <div className="store-list">
        {stockGroups.length===0&&<p className="store-empty">No materials recorded for this selection.</p>}
        {stockGroups.map(group=>{
          const store=stores.find(row=>row.id===group.storeId)
          const assigned=manager&&store?.manager_id===user.id
          const handoverAccepted=store?.review_status==='accepted'
          const canAdd=(assigned?handoverAccepted:controlsStore)&&group.deliveries.some(lot=>lot.status!=='rejected')
          return <details className="store-material-card" key={group.key}>
            <summary>
              <span className="store-material-identity">
                <strong>{group.item.name}</strong>
                <small>{group.storeName} · {group.item.category} · {group.item.kind==='consumable'?'Consumable':'Durable'}</small>
              </span>
              <span className="store-material-balance">
                <strong>{group.available} {group.item.unit}</strong>
                <small>Available</small>
              </span>
              <span className="store-material-count">{group.deliveries.length} {group.deliveries.length===1?'record':'records'}{group.pending>0&&` · ${group.pending} pending`}</span>
            </summary>
            <div className="store-material-history">
              {canAdd&&<details className="store-add-delivery">
                <summary>Add delivery</summary>
                <form className="store-form" onSubmit={event=>void createLot(event,group.storeId,group.item.id,!!assigned)}>
                  <div className="store-fields">
                    <label>Quantity ({group.item.unit})<input name="quantity" type="number" min="1" required/></label>
                    <label>Purchase reference<input name="purchase_reference" minLength={2} maxLength={120} required/></label>
                    <label>Supplier<input name="supplier" maxLength={150}/></label>
                  </div>
                  <button disabled={busy}>{assigned?'Submit for approval':'Record delivery'}</button>
                </form>
              </details>}
              <h3>Delivery history</h3>
              <ol className="store-delivery-history">
                {group.deliveries.map(lot=><li key={lot.id}>
                  <div className="store-delivery-details">
                    <strong>{lot.quantity} {lot.item.unit}</strong>
                    <small>{stamp(lot.created_at)} · Purchase {lot.purchase_reference}{lot.supplier?` · ${lot.supplier}`:''}</small>
                    <small>Recorded by {lot.received_by}{lot.accepted_by?` · Checked by ${lot.accepted_by}`:''}</small>
                    {lot.rejection_reason&&<small>Rejection reason: {lot.rejection_reason}</small>}
                  </div>
                  <div className="store-delivery-review">
                    <span className="store-delivery-status" data-status={lot.status}>{deliveryStatus[lot.status]??lot.status}</span>
                    {lot.status==='accepted'&&<small>{lot.available} {lot.item.unit} remaining</small>}
                    {assigned&&handoverAccepted&&lot.status==='pending'&&<div className="store-actions">
                      <button type="button" disabled={busy} onClick={()=>void action(`/store/lots/${lot.id}/accept`,{})}>Accept</button>
                      <button type="button" disabled={busy} onClick={()=>void action(`/store/lots/${lot.id}/reject`,{approve:false,notes:'Quantity or condition mismatch'})}>Reject</button>
                    </div>}
                  </div>
                </li>)}
              </ol>
            </div>
          </details>
        })}
      </div>
    </section>}
    {tab==='approvals'&&controlsStore&&<section className="store-list" aria-label="Stock entries awaiting approval">
      {pendingApprovals.length===0&&<p className="store-empty">No stock entries awaiting approval.</p>}
      {pendingApprovals.map(lot=><article className="store-stock-row" key={lot.id}>
        <div>
          <b>{lot.item.name} · {lot.quantity} {lot.item.unit}</b>
          <small>{lot.store_name} · Purchase {lot.purchase_reference}</small>
          <small>Submitted by {lot.received_by} · {stamp(lot.created_at)}</small>
        </div>
        {lot.received_by_id===user.id?<p>Awaiting another reviewer.</p>:<form className="store-actions" onSubmit={event=>{
          event.preventDefault()
          const submitter=(event.nativeEvent as SubmitEvent).submitter
          const approve=submitter?.getAttribute('value')==='approve'
          const notes=String(new FormData(event.currentTarget).get('notes')??'').trim()
          if(!approve&&!notes){setError('Enter a reason for rejecting this entry.');return}
          void action(`/store/lots/${lot.id}/approval`,{approve,notes})
        }}>
          <input name="notes" aria-label="Rejection reason" placeholder="Reason if rejecting"/>
          <button disabled={busy} value="approve">Approve</button>
          <button disabled={busy} value="reject">Reject</button>
        </form>}
      </article>)}
    </section>}
    {tab==='requests'&&<section>{has(user,'dean')&&queue.bucket==='new'&&<DeanAuthorizationMarks/>}{queue.bucket==='new'&&has(user,'chair')&&<StorePersonalSignatureSettings signer="chair" signature={chairSignature}/>}{queue.bucket==='new'&&manager&&<StorePersonalSignatureSettings signer="store_manager" signature={managerSignature}/>}<StoreRequestTabs newCount={newCount} bucket={queue.bucket} onChange={bucket=>{queue.setBucket(bucket);setOpenRequest(null)}}/>{queue.error&&<p className="store-error" role="alert">{queue.error}</p>}{queue.loading&&<p className="store-empty" role="status">Loading requests…</p>}<div className="store-list">{!queue.loading&&!queue.error&&!queue.rows.length&&<p className="store-empty">{queue.bucket==='new'?'No new requests need your action.':'No previous requests to display.'}</p>}{queue.rows.map(request=><article className="store-row" key={request.id}><button className="store-row-head" onClick={()=>{setOpenRequest(openRequest===request.id?null:request.id);setIssueError('');setNotes('')}} aria-expanded={openRequest===request.id}><span><b>{request.reference}</b><small>{request.requester_name} · {request.requester_position} · {request.store_name} · {stamp(request.created_at)}</small></span><span className="store-status">{stages[request.status]||request.status}</span><span>{openRequest===request.id?'−':manager&&request.status==='ready'&&queue.bucket==='new'?'Review':'+'}</span></button>{openRequest===request.id&&<div className="store-row-body"><p>{request.purpose} · {request.department} · {request.requester_contact}</p><div className="store-materials">{request.lines.map(line=><div key={line.id}><b>{line.name}</b><span>{line.quantity} {line.unit}{line.returned?` · ${line.returned} returned`:''}</span></div>)}</div>{request.assigned_manager_name&&<p>Sent to store man: <b>{request.assigned_manager_name}</b>{request.authorized_by?` · Confirmed by ${request.authorized_by}`:''}</p>}{['dean_review','coordinator_review'].includes(request.status)&&<p>Store man for this request: <b>{stores.find(row=>row.id===request.store_id)?.manager_name||'Not assigned'}</b></p>}{request.due_at&&<p>Return due: {stamp(request.due_at)}</p>}{request.notes&&<p>Decision: {request.notes}</p>}{request.chair_name&&<p>Confirmed by chair: <b>{request.chair_name}</b></p>}{request.issued_by&&<p>Issued by store manager: <b>{request.issued_by}</b></p>}
        {(request.status==='chair_review'&&has(user,'chair')&&request.chair_id===user.id||request.status==='dean_review'&&has(user,'dean')||request.status==='coordinator_review'&&controlsStore)&&<><label className="store-inline-label">Decision note<input value={notes} onChange={e=>setNotes(e.target.value)} placeholder={request.status==='chair_review'?'Optional note for dean':'Optional for confirmation; required for rejection'}/></label>{request.status==='chair_review'&&<StoreSignatureChoice label="Chair signature (optional)" image={chairSignature.image} fileRef={signatureInput} checkboxRef={chairUseSaved}/>}<div className="store-actions"><button disabled={busy||(request.status==='chair_review'&&chairSignature.loading)||request.status!=='chair_review'&&stores.find(row=>row.id===request.store_id)?.review_status!=='accepted'} onClick={()=>void decide(request,request.status==='chair_review'?'chair':request.status==='dean_review'?'dean':'coordinator',true)}>{request.status==='chair_review'?'Confirm & send to dean':'Confirm & send to store man'}</button>{request.status!=='chair_review'&&<button disabled={busy||!notes.trim()} onClick={()=>void decide(request,request.status==='dean_review'?'dean':'coordinator',false)}>Reject</button>}</div></>}
        {queue.bucket==='new'&&manager&&request.status==='ready'&&
          (request.kind==='durable'||request.assigned_manager_id===null||request.assigned_manager_id===user.id)&&
          <form className="store-issue-form" onSubmit={event=>void issue(event,request)}>
            <h3>{request.kind==='consumable'?'Review and issue':'Review and lend'}</h3>
            {request.kind==='consumable'?<div className="store-fields">
              <StoreSignatureChoice label="Store manager signature (optional)" image={managerSignature.image}/>
              {!request.has_signed_document&&<StoreFileInput label="Attach a signed form (optional)" name="document" accept="image/png,image/jpeg,application/pdf"/>}
            </div>:<>
              <label className="store-inline-check"><input type="checkbox" name="borrower_verified" required/> Borrower name and contact checked at handover</label>
              <label className="store-inline-label">Return due date and time<input type="datetime-local" name="due_at" required/></label>
            </>}
            <label className="store-inline-label">Issue note (optional)<input name="notes"/></label>
            {issueError&&<p className="store-error" role="alert">{issueError}</p>}
            <div className="store-actions"><button type="submit" disabled={busy||(request.kind==='consumable'&&managerSignature.loading)}>{busy?'Saving…':request.kind==='consumable'?'Issue materials':'Lend materials'}</button></div>
          </form>}
        {manager&&request.status==='borrowed'&&request.lines.filter(line=>line.returned<line.quantity).map(line=><div className="store-return" key={line.id}><label>{line.name} · {line.quantity-line.returned} outstanding<input type="number" min="1" max={line.quantity-line.returned} value={returnQty[line.id]??''} onChange={e=>setReturnQty({...returnQty,[line.id]:Number(e.target.value)})}/></label><button disabled={busy} onClick={()=>void returned(request,line)}>Record return</button></div>)}
        {request.kind==='consumable'&&<StoreRequestFiles requestId={request.id} hasAttachment={request.has_signed_document} form={queue.bucket==='previous'?request:undefined}/>}
        <details className="store-history"><summary>Full activity</summary>{request.events.map((entry,index)=><p key={index}>{stamp(entry.created_at)} · {entry.actor} · {entry.action.replaceAll('_',' ')}{entry.notes?` · ${entry.notes}`:''}</p>)}</details></div>}</article>)}<StoreRequestPager page={queue.page} total={queue.total} onChange={page=>{setOpenRequest(null);queue.setPage(page)}}/></div></section>}
    {tab==='loans'&&<section>
      {Boolean(overdueCount)&&<div className="store-overdue" role="alert"><h3>{overdueCount} overdue loan{overdueCount===1?'':'s'}</h3><p>Open Overdue below to see the borrowers and outstanding materials.</p></div>}
      <div className="store-loan-filters" role="group" aria-label="Loan status">{(['active','overdue','returned','all'] as const).map(value=><button key={value} className={loanStatus===value?'active':''} onClick={()=>{setLoanStatus(value);setLoanPage(0);setOpenRequest(null)}}>{value[0].toUpperCase()+value.slice(1)}</button>)}</div>
      <div className="store-list">{loans.length===0&&<p className="store-empty">No {loanStatus} durable-material loans in this store.</p>}{loans.map(loan=>{const late=loan.status==='borrowed'&&Boolean(loan.due_at)&&new Date(loan.due_at!).getTime()<Date.now();return <article className="store-row" key={loan.id}><button className="store-row-head" aria-expanded={openRequest===loan.id} onClick={()=>{setOpenRequest(openRequest===loan.id?null:loan.id);setNotes('')}}><span><b>{loan.reference} · {loan.requester_name}</b><small>{loan.store_name} · {loan.department} · {loan.requester_contact}</small></span><span className={`store-status${late?' store-status-late':''}`}>{late?'Overdue':loan.status==='returned'?'Returned':'On loan'}</span><span>{openRequest===loan.id?'−':'+'}</span></button>{openRequest===loan.id&&<div className="store-row-body"><p>Borrowed {stamp(loan.issued_at)} · Due {stamp(loan.due_at)}</p><p>Purpose: {loan.purpose}</p><div className="store-materials">{loan.lines.map(line=><div key={line.id}><b>{line.name}</b><span>{line.quantity} {line.unit} borrowed · {line.returned} returned · {line.quantity-line.returned} outstanding</span></div>)}</div>{manager&&loan.status==='borrowed'&&<><label className="store-inline-label">Return note<input value={notes} onChange={e=>setNotes(e.target.value)} placeholder="Condition or handover note"/></label>{loan.lines.filter(line=>line.returned<line.quantity).map(line=><div className="store-return" key={line.id}><label>{line.name} · {line.quantity-line.returned} outstanding<input type="number" min="1" max={line.quantity-line.returned} value={returnQty[line.id]??''} onChange={e=>setReturnQty({...returnQty,[line.id]:Number(e.target.value)})}/></label><button disabled={busy} onClick={()=>void returned(loan,line)}>Record return</button></div>)}</>}<details className="store-history"><summary>Borrowing and return history</summary>{loan.events.map((entry,index)=><p key={index}>{stamp(entry.created_at)} · {entry.actor} · {entry.action.replaceAll('_',' ')}{entry.notes?` · ${entry.notes}`:''}</p>)}</details></div>}</article>})}</div>
      {loanTotal>25&&<div className="store-pages"><button disabled={loanPage===0} onClick={()=>setLoanPage(loanPage-1)}>Previous</button><span>{loanPage+1} / {Math.ceil(loanTotal/25)}</span><button disabled={(loanPage+1)*25>=loanTotal} onClick={()=>setLoanPage(loanPage+1)}>Next</button></div>}
    </section>}
    {tab==='report'&&<StoreReport key={storeId} storeId={storeId} liveRevision={liveRevision} stages={stages}/>}
  </div>
}
