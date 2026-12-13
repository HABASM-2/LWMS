import {useRef,useState} from 'react'
import {api} from './lib/api'
import type {PrintableStoreRequest} from './StorePrintForm'
import {StoreRequestFiles} from './StoreFilePreviews'
import {storeCount,StoreLiveStatus} from './StoreLive'
import type {StoreLiveState} from './StoreLive'
import {StorePersonalSignatureSettings, StoreSignatureChoice, useStorePersonalSignature} from './StorePersonalSignature'
import {StoreRequestPager, StoreRequestTabs, useStoreRequestQueue} from './StoreRequestQueue'
import {prepareAuthorizationImage} from './lib/storeSignature'
import './store.css'

type Request=PrintableStoreRequest & {id:number;has_signed_document:boolean}
const statusLabel:Record<string,string>={chair_review:'Needs confirmation',dean_review:'Sent to dean',ready:'Approved by dean',rejected:'Rejected by dean',issued:'Issued'}

export function ChairDesk({live}:{live:StoreLiveState}){
  const newCount=storeCount(live.summary?.new_requests)
  const queue=useStoreRequestQueue<Request>('all',true,live.summary&&`${live.summary.revision}:${newCount}`)
  const[open,setOpen]=useState<number|null>(null),[notes,setNotes]=useState<Record<number,string>>({})
  const[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const signature=useStorePersonalSignature('chair')
  const signatureInput=useRef<HTMLInputElement>(null)
  const useSavedSignature=useRef<HTMLInputElement>(null)
  async function confirm(request:Request){setBusy(true);setError('');setNotice('');try{const signature_base64=await prepareAuthorizationImage(signatureInput.current?.files?.[0]??null,'signature');await api(`/store/requests/${request.id}/chair`,{method:'POST',body:JSON.stringify({approve:true,notes:notes[request.id]?.trim()||null,signature_base64,use_saved_signature:useSavedSignature.current?.checked??false})});setNotice(`${request.reference} confirmed and sent to the dean.`);setOpen(null);if(signature_base64)signature.refresh();queue.refresh()}catch(value){setError(value instanceof Error?value.message:'Unable to confirm request')}finally{setBusy(false)}}
  return <div className="store-page chair-desk"><div className="store-intro"><div><p className="eyebrow">CHAIR REVIEW</p><h2>Material requests</h2><p>Confirm requests addressed to you and forward them to the dean.</p></div></div>
    <StoreLiveStatus status={live.status} count={newCount}/>
    {error&&<p className="store-error" role="alert">{error}</p>}{notice&&<p className="store-notice" role="status">{notice}</p>}
    {queue.bucket==='new'&&<StorePersonalSignatureSettings signer="chair" signature={signature}/>}
    <StoreRequestTabs newCount={newCount} bucket={queue.bucket} onChange={bucket=>{queue.setBucket(bucket);setOpen(null)}}/>{queue.error&&<p className="store-error" role="alert">{queue.error}</p>}{queue.loading&&<p className="store-empty" role="status">Loading requests…</p>}<div className="store-list">{!queue.loading&&!queue.error&&!queue.rows.length&&<p className="store-empty">{queue.bucket==='new'?'No new requests need your action.':'No previous requests to display.'}</p>}{queue.rows.map(request=><article className="store-row" key={request.id}>
      <button type="button" className="store-row-head" aria-expanded={open===request.id} onClick={()=>setOpen(open===request.id?null:request.id)}><span><b>{request.reference} · {request.requester_name}</b><small>{request.department} · {request.store_name} · {new Date(request.created_at).toLocaleString()}</small></span><span className="store-status">{statusLabel[request.status]||request.status}</span><span>{open===request.id?'−':'+'}</span></button>
      {open===request.id&&<div className="store-row-body"><p>{request.purpose}</p>{request.chair_name&&<p>Confirmed by chair: <b>{request.chair_name}</b></p>}{request.issued_by&&<p>Issued by store manager: <b>{request.issued_by}</b></p>}<StoreRequestFiles requestId={request.id} hasAttachment={request.has_signed_document} form={queue.bucket==='previous'?request:undefined}/><div className="store-materials">{request.lines.map(line=><div key={line.id}><b>{line.name}</b><span>{line.quantity} {line.unit}</span></div>)}</div>{request.status==='chair_review'&&<><label className="store-discrepancy">Note for dean (optional)<input value={notes[request.id]||''} onChange={event=>setNotes({...notes,[request.id]:event.target.value})}/></label><StoreSignatureChoice label="Chair signature (optional)" image={signature.image} fileRef={signatureInput} checkboxRef={useSavedSignature}/><div className="store-actions"><button type="button" disabled={busy||signature.loading} onClick={()=>void confirm(request)}>Confirm &amp; send to dean</button></div></>}</div>}
    </article>)}<StoreRequestPager page={queue.page} total={queue.total} onChange={page=>{setOpen(null);queue.setPage(page)}}/></div>
  </div>
}
