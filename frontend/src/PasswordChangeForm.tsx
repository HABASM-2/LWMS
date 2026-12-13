import {useState} from 'react'
import type {FormEvent} from 'react'
import {api} from './lib/api'

export function PasswordChangeForm({firstLogin=false,onSaved}:{
  firstLogin?:boolean;onSaved?:()=>Promise<void>
}) {
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form=event.currentTarget
    const values=new FormData(form)
    const current=String(values.get('current_password')??'')
    const next=String(values.get('new_password')??'')
    setError('')
    setNotice('')
    if(next!==values.get('confirm_password')) {setError('The new passwords do not match.');return}
    if(next===current) {setError('Choose a password different from your current password.');return}
    setBusy(true)
    try {
      await api('/auth/change-password',{method:'POST',body:JSON.stringify({current_password:current,new_password:next})})
      form.reset()
      setNotice('Password changed.')
      if(onSaved) await onSaved()
    } catch(value) {
      setError(value instanceof Error?value.message:'Unable to change your password.')
    } finally {
      setBusy(false)
    }
  }

  return <form className={firstLogin?'login-form':'account-password-form'} onSubmit={save}>
    <label>{firstLogin?'Temporary password':'Current password'}<input name="current_password" type="password" autoComplete="current-password" required disabled={busy}/></label>
    <label>New password<input name="new_password" type="password" autoComplete="new-password" minLength={8} required disabled={busy}/></label>
    <label>Confirm new password<input name="confirm_password" type="password" autoComplete="new-password" minLength={8} required disabled={busy}/></label>
    {error&&<p className="form-message" role="alert">{error}</p>}
    {notice&&<p className="form-message" role="status">{notice}</p>}
    <button className={firstLogin?'primary login-submit':'primary'} disabled={busy}>{busy?'Saving…':firstLogin?'Save password & continue':'Change password'}{firstLogin&&<span aria-hidden="true">→</span>}</button>
  </form>
}

export function AccountSettings() {
  return <section className="panel account-settings">
    <h2>Change your password</h2>
    <p>Enter your current password and choose a new password with at least eight characters.</p>
    <PasswordChangeForm/>
  </section>
}
