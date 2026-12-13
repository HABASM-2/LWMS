import {useEffect, useState} from 'react'
import type {ComponentProps} from 'react'
import {api, apiResponse} from './lib/api'
import {StorePrintForm} from './StorePrintForm'
import type {Marks, PrintableStoreRequest, RequestSignatures} from './StorePrintForm'

type RequestImages = {signatures?:RequestSignatures;dean_marks?:Marks}

function useFileUrl(file?: Blob) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    if (!file) {setUrl('');return}
    const source = URL.createObjectURL(file)
    setUrl(source)
    return () => URL.revokeObjectURL(source)
  }, [file])
  return url
}

function FilePreview({url, type, label}:{url:string;type:string;label:string}) {
  if (type==='application/pdf') {
    return <div className="store-document-preview">
      <object data={url} type={type} aria-label={label}><a href={url} target="_blank" rel="noreferrer">Open {label}</a></object>
      <a href={url} target="_blank" rel="noreferrer">Open PDF in a new tab</a>
    </div>
  }
  return <img className="store-image-preview" src={url} alt={label}/>
}

export function StoreFileInput({label, onChange, ...props}:Omit<ComponentProps<'input'>,'type'> & {label:string}) {
  const [file,setFile]=useState<File>()
  const url=useFileUrl(file)
  return <div className="store-preview-field">
    <label className="store-file">{label}<input {...props} type="file" onChange={event=>{
      setFile(event.target.files?.[0])
      onChange?.(event)
    }}/></label>
    {file&&url&&['image/png','image/jpeg','application/pdf'].includes(file.type)&&<FilePreview url={url} type={file.type} label={file.name}/>}
  </div>
}

export function StoreImageGallery({images}:{images:[string,string|undefined][]}) {
  return <div className="store-image-gallery">{images.map(([label,source])=>source&&
    <figure key={label}><img className="store-image-preview" src={source} alt={label}/><figcaption>{label}</figcaption></figure>
  )}</div>
}

export function StoreRequestFiles({requestId, hasAttachment, form}:{requestId:number;hasAttachment:boolean;form?:PrintableStoreRequest}) {
  const [images,setImages]=useState<RequestImages>()
  const [error,setError]=useState('')
  const [attachment,setAttachment]=useState<Blob>()
  const [attachmentError,setAttachmentError]=useState('')
  const [loading,setLoading]=useState(false)
  const [formOpen,setFormOpen]=useState(false)
  const url=useFileUrl(attachment)
  const requestPath=`/store/requests/${requestId}`

  useEffect(()=>{
    if (form&&!formOpen) return
    const controller=new AbortController()
    setError('')
    api<RequestImages>(`${requestPath}/${form?'form-images':'images'}`,{signal:controller.signal}).then(value=>{
      if (!controller.signal.aborted) setImages(value)
    }).catch(value=>{
      if(!controller.signal.aborted) setError(value.message)
    })
    return ()=>controller.abort()
  },[requestPath,Boolean(form),form?.status,formOpen])

  async function viewAttachment() {
    setLoading(true)
    setAttachmentError('')
    try {
      setAttachment(await (await apiResponse(`${requestPath}/signed-document`)).blob())
    } catch(value) {
      setAttachmentError(value instanceof Error?value.message:'Could not open the signed form.')
    } finally {
      setLoading(false)
    }
  }

  const saved:[string,string|undefined][]=[
    ['Chair signature',images?.signatures?.chair],
    ['Dean signature',images?.dean_marks?.signature],
    ['Official seal',images?.dean_marks?.seal],
    ['Store manager signature',images?.signatures?.store_manager],
  ]
  return <section className="store-request-files" aria-label="Signatures and attachments">
    {form?<details className="store-history store-view-form" onToggle={event=>{
      const open=event.currentTarget.open
      if(!open) setImages(undefined)
      setFormOpen(open)
    }}>
      <summary>View form</summary>
      {formOpen&&(error?<p className="store-error" role="alert">{error}</p>:images
        ?<StorePrintForm result={{...form,...images}} preview/>
        :<p role="status">Loading form…</p>)}
    </details>:saved.some(([,source])=>source)&&<StoreImageGallery images={saved}/>}
    {!form&&error&&<p className="store-error" role="alert">{error}</p>}
    {hasAttachment&&<div className="store-actions">
      {!attachment&&<button type="button" onClick={()=>void viewAttachment()} disabled={loading}>{loading?'Opening…':'View signed form'}</button>}
      {attachmentError&&<p className="store-error" role="alert">{attachmentError}</p>}
    </div>}
    {attachment&&url&&<><FilePreview url={url} type={attachment.type} label="Saved signed form"/><a href={url} download={`signed-form.${attachment.type==='application/pdf'?'pdf':attachment.type==='image/png'?'png':'jpg'}`}>Download signed form</a></>}
  </section>
}
