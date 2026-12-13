import {useEffect,useRef,useState} from 'react'
import type {FormEvent} from 'react'
import {flushSync} from 'react-dom'
import {api} from './lib/api'
import {StoreFileInput} from './StoreFilePreviews'
import {approved, StorePrintForm} from './StorePrintForm'
import type {PrintableStoreRequest} from './StorePrintForm'
import {encodeOptionalSignature, SIGNATURE_FILE_TYPES} from './lib/storeSignature'
import './store.css'

type Item={id:number;store_id:number;name:string;kind:'consumable'|'durable';unit:string;category:string;available:number}
type Catalog={stores:{id:number;name:string;location:string}[];items:Item[];chairs:{id:number;name:string}[]}
type Request=Omit<PrintableStoreRequest,'lines'> & {kind:'consumable'|'durable';assigned_manager_name:string|null;due_at:string|null;lines:(Item&{quantity:number;returned:number})[]}
const labels:Record<string,string>={chair_review:'Waiting for chair review',dean_review:'Waiting for dean review',coordinator_review:'Waiting for store controller review',ready:'Authorized for collection',borrowed:'On loan',issued:'Issued',returned:'Returned',rejected:'Rejected'}

export function PublicStorePage(){
  const[catalog,setCatalog]=useState<Catalog>({stores:[],items:[],chairs:[]}),[mode,setMode]=useState<'request'|'track'>('request')
  const[storeId,setStoreId]=useState(''),[kind,setKind]=useState<'consumable'|'durable'>('consumable'),[position,setPosition]=useState<'staff'|'chair'|'dean'>('staff'),[chairId,setChairId]=useState('')
  const[lines,setLines]=useState<{item_id:number;quantity:number}[]>([{item_id:0,quantity:1}]),[reference,setReference]=useState(''),[result,setResult]=useState<Request|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
  const printForm=useRef<HTMLDivElement>(null)
  const deanMarks=result&&approved(result)?result.dean_marks:undefined
  useEffect(()=>{void api<Catalog>('/store/public/catalog').then(setCatalog).catch(value=>setError(value instanceof Error?value.message:'Materials are unavailable'))},[])
  async function submit(event:FormEvent<HTMLFormElement>){event.preventDefault();setError('');setBusy(true);const form=new FormData(event.currentTarget);try{
    const signature_base64=kind==='consumable'?await encodeOptionalSignature(form.get('signature')):undefined
    const row=await api<Request>('/store/public/requests',{method:'POST',body:JSON.stringify({requester_name:form.get('name'),requester_contact:form.get('contact'),department:form.get('department'),purpose:form.get('purpose'),kind,requester_position:position,chair_id:kind==='consumable'&&position==='staff'?Number(chairId):null,store_id:Number(storeId),lines,signature_base64})})
    setResult(row);setReference(row.reference);setMode('track')
  }catch(value){setError(value instanceof Error?value.message:'Could not submit request')}finally{setBusy(false)}}
  async function track(event?:FormEvent){event?.preventDefault();setError('');setBusy(true);try{setResult(await api<Request>(`/store/public/requests/${encodeURIComponent(reference.trim().toUpperCase())}`))}catch(value){setResult(null);setError(value instanceof Error?value.message:'Request not found')}finally{setBusy(false)}}
  async function printRequest() {
    if (!result) return
    setError('')
    setBusy(true)
    try {
      const latest=await api<Request>(`/store/public/requests/${encodeURIComponent(result.reference)}`,{cache:'no-store'})
      flushSync(()=>setResult(latest))
      const images = Array.from(printForm.current?.querySelectorAll('img') ?? [])
      await Promise.all(images.map(image => image.decode()))
      window.print()
    } catch {
      setError('The signature or seal could not be prepared for printing. Check the request status and try again.')
    } finally {
      setBusy(false)
    }
  }
  const available=catalog.items.filter(item=>String(item.store_id)===storeId&&item.kind===kind)
  function changeSelection(nextStore:string,nextKind:'consumable'|'durable'){setStoreId(nextStore);setKind(nextKind);setLines([{item_id:0,quantity:1}])}
  return <main className="public-store"><header><div><b>BDU-BIT</b><span>Materials store</span></div><a href="/login">Staff sign in</a></header><div className="public-store-inner"><div className="public-store-heading"><p>MATERIALS STORE</p><h1>Request materials</h1><span>Consumables follow official review. Durable materials are lent and returned.</span></div><div className="store-tabs" role="tablist"><button className={mode==='request'?'active':''} onClick={()=>{setMode('request');setResult(null)}}>New request</button><button className={mode==='track'?'active':''} onClick={()=>setMode('track')}>Track by reference</button></div>{error&&<p className="store-error" role="alert">{error}</p>}
    {mode==='request'&&<form className="public-store-form" onSubmit={submit}><div className="store-fields"><label>Full name<input name="name" required/></label><label>Phone or email<input name="contact" required/></label><label>Department / unit<input name="department" required/></label><label>Requester position<select value={position} onChange={event=>setPosition(event.target.value as typeof position)}><option value="staff">Staff member</option><option value="chair">Department chair</option><option value="dean">Dean</option></select></label><label>Store<select value={storeId} onChange={event=>changeSelection(event.target.value,kind)} required><option value="">Choose store</option>{catalog.stores.map(row=><option key={row.id} value={row.id}>{row.name} · {row.location}</option>)}</select></label><label>Material type<select value={kind} onChange={event=>changeSelection(storeId,event.target.value as typeof kind)}><option value="consumable">Consumable · አላቂ</option><option value="durable">Durable · ቋሚ</option></select></label>{kind==='consumable'&&position==='staff'&&<label>Responsible chair<select value={chairId} onChange={event=>setChairId(event.target.value)} required><option value="">Choose chair</option>{catalog.chairs.map(row=><option key={row.id} value={row.id}>{row.name}</option>)}</select></label>}</div><label>Purpose<textarea name="purpose" rows={3} required/></label>{kind==='consumable'&&<StoreFileInput label="Your signature for the printable form (optional)" name="signature" accept={SIGNATURE_FILE_TYPES}/>}<h2>Requested materials</h2>{lines.map((line,index)=><div className="store-line" key={index}><select aria-label={`Material ${index+1}`} value={line.item_id||''} onChange={event=>setLines(rows=>rows.map((row,i)=>i===index?{...row,item_id:Number(event.target.value)}:row))} required><option value="">Choose available material</option>{available.map(item=><option key={item.id} value={item.id}>{item.name} · {item.available} {item.unit} available</option>)}</select><input aria-label={`Quantity ${index+1}`} type="number" min="1" max={available.find(item=>item.id===line.item_id)?.available} value={line.quantity} onChange={event=>setLines(rows=>rows.map((row,i)=>i===index?{...row,quantity:Number(event.target.value)}:row))} required/>{lines.length>1&&<button type="button" aria-label="Remove material" onClick={()=>setLines(rows=>rows.filter((_,i)=>i!==index))}>×</button>}</div>)}<div className="store-actions"><button type="button" onClick={()=>setLines(rows=>[...rows,{item_id:0,quantity:1}])}>Add material</button></div>{kind==='consumable'&&<p className="store-hint">Staff: chair then dean. Chair: dean. Dean: store controller. After authorization, check the request status to print or save the form as a PDF.</p>}<button className="store-submit" disabled={busy||!storeId||available.length===0}>{busy?'Submitting…':'Submit request'}</button></form>}
    {mode==='track'&&<section className="public-store-form"><form className="store-track" onSubmit={track}><label>Request reference<input value={reference} onChange={event=>setReference(event.target.value)} placeholder="WS-XXXXXXXXXXXX" required/></label><button disabled={busy}>Check status</button></form>{result&&<div className="store-result"><p className="eyebrow">{result.reference}</p><h2>{labels[result.status]||result.status}</h2><p>{result.store_name} · {result.requester_name} · {result.department}</p>{result.assigned_manager_name&&<p>Store man: {result.assigned_manager_name}</p>}<div className="store-materials">{result.lines.map(line=><div key={line.id}><b>{line.name}</b><span>{line.quantity} {line.unit}{line.returned?` · ${line.returned} returned`:''}</span></div>)}</div>{result.kind==='consumable'&&<><p>{deanMarks?'You can print or save the authorized form with the Dean’s signature and seal.':approved(result)?'You can print or save the authorized form.':result.status==='rejected'?'This request was rejected.':'Check the status again after approval to print the authorized form.'}</p><button className="store-submit" disabled={busy} onClick={()=>void printRequest()}>Print or save as PDF</button></>}{result.kind==='durable'&&result.status==='ready'&&<p>Visit the store man to borrow the materials. A return date and time will be recorded.</p>}{result.status==='borrowed'&&result.due_at&&<p>Return by {new Date(result.due_at).toLocaleString()}.</p>}</div>}</section>}</div>
    {result?.kind==='consumable'&&<StorePrintForm result={result} formRef={printForm}/>}</main>
}
