import {useEffect, useState} from 'react'
import type {FormEvent} from 'react'
import {api} from './lib/api'
import './dean-settings.css'

type ResetImpact = {retained_account:string;other_accounts:number;records:number;uploaded_files:number}
const RESET_PATH='/settings/database-reset'
const PHRASE='RESET LWMS'
const steps=['Review data','Verify password','Confirm reset'] as const

export function DeanSettings() {
  const [impact,setImpact]=useState<ResetImpact>()
  const [step,setStep]=useState(0)
  const [confirmation,setConfirmation]=useState('')
  const [phrase,setPhrase]=useState('')
  const [acknowledged,setAcknowledged]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [revision,setRevision]=useState(0)

  useEffect(()=>{
    const controller=new AbortController()
    api<ResetImpact>(RESET_PATH,{signal:controller.signal,cache:'no-store'})
      .then(data=>{if(!controller.signal.aborted)setImpact(data)})
      .catch(value=>{if(!controller.signal.aborted)setError(value.message)})
    return ()=>controller.abort()
  },[revision])

  function goTo(next:number) {
    setStep(next)
    setError('')
    setConfirmation('')
    setPhrase('')
    setAcknowledged(false)
    if(next===0)setRevision(value=>value+1)
  }

  async function verify(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form=event.currentTarget
    const password=new FormData(form).get('password')
    setBusy(true)
    setError('')
    try {
      const {confirmation_token}=await api<{confirmation_token:string}>(`${RESET_PATH}/verify`,{method:'POST',body:JSON.stringify({password})})
      form.reset()
      setConfirmation(confirmation_token)
      setStep(2)
    } catch(value) {
      setError(value instanceof Error?value.message:'Could not verify your password.')
    } finally {
      setBusy(false)
    }
  }

  async function execute(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if(!confirmation||phrase!==PHRASE||!acknowledged)return
    setBusy(true)
    setError('')
    try {
      const {uploads_cleared}=await api<{uploads_cleared:boolean}>(RESET_PATH,{
        method:'POST',
        body:JSON.stringify({confirmation_token:confirmation,phrase,acknowledge_data_loss:acknowledged}),
      })
      localStorage.removeItem('lwms_token')
      window.location.replace(`/login?databaseReset=${uploads_cleared?'complete':'uploads-pending'}`)
    } catch(value) {
      setError(value instanceof Error?value.message:'Could not reset the database.')
    } finally {
      setBusy(false)
    }
  }

  return <section className="dean-reset panel">
    <h2>Start with a fresh database</h2>
    <p>Reset LWMS to remove operational records, all other accounts, and uploaded files. Your Dean account and password are kept so you can sign in again.</p>
    <ol className="dean-reset-steps" aria-label="Reset confirmation steps">
      {steps.map((label,index)=><li key={label} aria-current={step===index?'step':undefined}>{index+1}. {label}</li>)}
    </ol>
    {step===0&&<>
      {impact?<><dl className="dean-reset-impact">
        <div><dt>Other accounts</dt><dd>{impact.other_accounts.toLocaleString()}</dd></div>
        <div><dt>Application records</dt><dd>{impact.records.toLocaleString()}</dd></div>
        <div><dt>Uploaded files</dt><dd>{impact.uploaded_files.toLocaleString()}</dd></div>
      </dl><p><strong>Account kept</strong> {impact.retained_account}</p></>:!error&&<p role="status">Checking existing data…</p>}
      <p className="dean-reset-warning">This permanently removes facilities, resources, schedules, requests, stock, maintenance and audit history, signatures, seals, and attachments.</p>
      <button type="button" className="primary" disabled={!impact} onClick={()=>goTo(1)}>Continue to verification</button>
      {error&&<button type="button" className="secondary" onClick={()=>goTo(0)}>Retry preview</button>}
    </>}
    {step===1&&<form onSubmit={verify}>
      <label>Current Dean password<input type="password" name="password" autoComplete="current-password" required disabled={busy}/></label>
      <div className="form-actions">
        <button type="button" className="secondary" disabled={busy} onClick={()=>goTo(0)}>Back</button>
        <button className="primary" disabled={busy}>{busy?'Verifying…':'Verify and continue'}</button>
      </div>
    </form>}
    {step===2&&<form onSubmit={execute}>
      <p className="dean-reset-warning">This is the final step. The reset cannot be undone.</p>
      <label>Type <strong>{PHRASE}</strong> to continue<input name="phrase" value={phrase} onChange={event=>setPhrase(event.target.value)} autoComplete="off" disabled={busy} required/></label>
      <label className="dean-reset-check"><input type="checkbox" checked={acknowledged} onChange={event=>setAcknowledged(event.target.checked)} disabled={busy} required/>
        I understand that all records, uploaded files, and accounts except my Dean account will be deleted.</label>
      <div className="form-actions">
        <button type="button" className="secondary" disabled={busy} onClick={()=>goTo(0)}>Cancel reset</button>
        <button className="primary danger" disabled={busy||phrase!==PHRASE||!acknowledged}>{busy?'Resetting LWMS…':'Permanently reset LWMS'}</button>
      </div>
    </form>}
    {error&&<p className="form-message" role="alert">{error}</p>}
  </section>
}
