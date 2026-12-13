import {useEffect, useState} from 'react'
import type {FormEvent, Ref} from 'react'
import {api} from './lib/api'
import {prepareAuthorizationImage, SIGNATURE_FILE_TYPES} from './lib/storeSignature'
import {StoreFileInput, StoreImageGallery} from './StoreFilePreviews'

type Signer = 'chair' | 'store_manager'
type ImageResponse = {image:string|null}
const signaturePath=(signer:Signer)=>`/store/personal-signatures/${signer}`

export function useStorePersonalSignature(signer:Signer, enabled=true) {
  const [version,setVersion]=useState(0)
  const [result,setResult]=useState<{version:number;image:string|null;error?:string}>()
  useEffect(()=>{
    if(!enabled)return
    const controller=new AbortController()
    api<ImageResponse>(signaturePath(signer),{signal:controller.signal}).then(({image})=>{
      if(!controller.signal.aborted)setResult({version,image})
    }).catch(value=>{
      if(!controller.signal.aborted)setResult({version,image:null,error:value.message})
    })
    return ()=>controller.abort()
  },[enabled,signer,version])
  const current=result?.version===version?result:undefined
  return {
    image:current?.image,
    error:current?.error,
    loading:enabled&&!current,
    refresh:()=>setVersion(value=>value+1),
    saved:(image:string|null)=>setResult({version,image}),
  }
}

export function StorePersonalSignatureSettings({signer,signature}:{
  signer:Signer;signature:ReturnType<typeof useStorePersonalSignature>
}) {
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [formVersion,setFormVersion]=useState(0)
  const title=signer==='chair'?'Chair signature':'Store manager signature'

  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const file=new FormData(event.currentTarget).get('signature')
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const signature_base64=await prepareAuthorizationImage(file,'signature')
      if (!signature_base64) throw new Error('Choose a signature image.')
      const {image}=await api<ImageResponse>(signaturePath(signer),{method:'POST',body:JSON.stringify({signature_base64})})
      signature.saved(image)
      setFormVersion(value=>value+1)
      setNotice('Signature saved for future requests.')
    } catch(value) {
      setError(value instanceof Error?value.message:'Could not save the signature.')
    } finally {
      setBusy(false)
    }
  }

  return <details className="store-marks-settings">
    <summary>{title}{signature.image?' · Saved':''}</summary>
    {signature.image&&<StoreImageGallery images={[[`Saved ${title.toLowerCase()}`,signature.image]]}/>}
    <form className="store-form" key={formVersion} onSubmit={save}>
      <StoreFileInput label={signature.image?'Choose a replacement':'Choose a signature'} name="signature" accept={SIGNATURE_FILE_TYPES} disabled={busy} required/>
      <button disabled={busy}>{busy?'Saving…':signature.image?'Replace signature':'Save signature'}</button>
      {notice&&<p role="status">{notice}</p>}
      {(error||signature.error)&&<p className="store-error" role="alert">{error||signature.error}</p>}
    </form>
  </details>
}

export function StoreSignatureChoice({image,fileRef,checkboxRef,label}:{
  image?:string|null;fileRef?:Ref<HTMLInputElement>;checkboxRef?:Ref<HTMLInputElement>;label:string
}) {
  return image
    ?<label className="store-inline-check"><input type="checkbox" name="use_saved_signature" ref={checkboxRef} defaultChecked/> Use my saved signature</label>
    :<StoreFileInput label={label} name="signature" ref={fileRef} accept={SIGNATURE_FILE_TYPES}/>
}
