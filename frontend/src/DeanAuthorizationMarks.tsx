import {useEffect, useState} from 'react'
import type {FormEvent} from 'react'
import {api} from './lib/api'
import {StoreFileInput, StoreImageGallery} from './StoreFilePreviews'
import type {Marks} from './StorePrintForm'

import {prepareAuthorizationImage, SIGNATURE_FILE_TYPES} from './lib/storeSignature'
const MARKS_PATH = '/store/dean/authorization-marks'

export function DeanAuthorizationMarks() {
  const [marks,setMarks]=useState<Marks>()
  const [formVersion,setFormVersion]=useState(0)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    api<{images?:Marks}>(MARKS_PATH, {signal: controller.signal})
      .then(result => setMarks(result.images))
      .catch(value => {
        if (!controller.signal.aborted) setError(value.message)
      })
    return () => controller.abort()
  }, [])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const files = new FormData(form)
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const [signature_base64, seal_base64] = await Promise.all([
        prepareAuthorizationImage(files.get('signature'), 'signature'),
        prepareAuthorizationImage(files.get('seal'), 'seal'),
      ])
      if (!signature_base64 && !seal_base64) throw new Error('Choose a new signature or seal.')
      const result = await api<{images?:Marks}>(MARKS_PATH, {
        method: 'POST',
        body: JSON.stringify({signature_base64, seal_base64}),
      })
      setMarks(result.images)
      setMessage('Saved. These images will appear on consumable requests you approve from now on.')
      setFormVersion(value=>value+1)
    } catch (value) {
      setError(value instanceof Error ? value.message : 'Could not save the signature and seal.')
    } finally {
      setBusy(false)
    }
  }

  return <details className="store-marks-settings">
    <summary>Dean’s signature and seal{marks && ' · Configured'}</summary>
    {marks&&<StoreImageGallery images={[['Saved Dean signature',marks.signature],['Saved official seal',marks.seal]]}/>}
    <form className="store-form" key={formVersion} onSubmit={save}>
      <p>{marks?'Choose either image or both. The saved image is kept for any field you leave blank.':'Choose both a signature and a seal.'} PNG or JPEG, up to 15 MB per image.</p>
      <div className="store-fields">
        <StoreFileInput label="Dean’s signature" name="signature" accept={SIGNATURE_FILE_TYPES} required={!marks} disabled={busy}/>
        <StoreFileInput label="Official seal" name="seal" accept={SIGNATURE_FILE_TYPES} required={!marks} disabled={busy}/>
      </div>
      <button disabled={busy}>{busy ? 'Saving…' : marks ? 'Save changes' : 'Save signature and seal'}</button>
      {message && <p role="status">{message}</p>}
      {error && <p className="store-error" role="alert">{error}</p>}
    </form>
  </details>
}
