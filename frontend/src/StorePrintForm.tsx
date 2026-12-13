import type {Ref} from 'react'

export type Marks = {signature:string;seal:string}
export type RequestSignatures = Partial<Record<'requester'|'chair'|'store_manager',string>>
export type PrintableStoreRequest = {
  reference:string
  requester_name:string
  chair_name:string|null
  issued_by:string|null
  authorized_by:string|null
  store_name:string|null
  department:string
  purpose:string
  created_at:string
  status:string
  lines:{id:number;name:string;unit:string;quantity:number}[]
  dean_marks?:Marks
  signatures?:RequestSignatures
}

export const approved=(row:PrintableStoreRequest)=>['ready','issued','borrowed','returned'].includes(row.status)

function PrintSignature({source,label}:{source?:string;label:string}) {
  return source?<img className="store-print-signature" src={source} alt={label}/>:<span className="store-print-signature-line"/>
}

export function StorePrintForm({result,formRef,preview=false}:{result:PrintableStoreRequest;formRef?:Ref<HTMLDivElement>;preview?:boolean}) {
  const deanMarks=approved(result)?result.dean_marks:undefined
  const signatures=result.signatures
  return <div className={preview?"store-print store-print-preview":"store-print"} lang="am" ref={formRef}>
      <div className="store-print-heading"><h1>በባህር ዳር ቴክኖሎጂ ኢንስቲቱዩት</h1><p>Bahir Dar Institute of Technology</p><h2>የሜካኒካልና ኢንዱስትሪያል ምህንድስና ፋኩሊቲ</h2><p>Faculty of Mechanical and Industrial Engineering</p><h2>የእቃ መጠየቂያ ፎርም</h2><p>Materials request form</p></div>
      <div className="store-print-reference"><span>መጠቀሻ ቁጥር / Reference: {result.reference}</span><span>{approved(result)?'የተፈቀደ / Authorized':result.status==='rejected'?'ውድቅ ሆኗል / Rejected':'በግምገማ ላይ / Pending approval'}</span></div>
      <div className="store-print-fields"><p><b>የጠያቂው ሙሉ ስም / Requester:</b> {result.requester_name}</p><p><b>ቀን / Date:</b> {new Date(result.created_at).toLocaleDateString()}</p><p className="store-print-wide"><b>የጠየቀበት ምክንያት / Purpose:</b> {result.purpose}</p><p><b>ክፍል / Department:</b> {result.department}</p><p><b>መጋዘን / Store:</b> {result.store_name}</p></div>
      <table><thead><tr><th>ተ.ቁ<br/>No.</th><th>የእቃው አይነት<br/>Material</th><th>መለኪያ<br/>Unit</th><th>ብዛት<br/>Qty</th><th>ሴሪያል ቁጥር<br/>Serial No.</th><th>ሞዴል ቁጥር<br/>Model No.</th><th>ምርመራ<br/>Remarks</th></tr></thead><tbody>{result.lines.map((line,index)=><tr key={line.id}><td>{index+1}</td><td>{line.name}</td><td>{line.unit}</td><td>{line.quantity}</td><td></td><td></td><td></td></tr>)}</tbody></table>
      <div className="store-print-approval">
        <div className="store-print-signatures">
          <p>የጠያቂው ፊርማ / Requester signature <strong className="store-print-official">{result.requester_name}</strong><PrintSignature source={signatures?.requester} label="Requester’s signature"/></p>
          <p>ቸር ሆልደር ፊርማ / Chair signature {result.chair_name&&<strong className="store-print-official">{result.chair_name}</strong>}<PrintSignature source={signatures?.chair} label="Chair’s signature"/></p>
          <p>የፈቀደው ክፍል ሃላፊና ፊርማ / Authorizing official and signature
            {approved(result)&&result.authorized_by&&<strong className="store-print-official">{result.authorized_by}</strong>}<PrintSignature source={deanMarks?.signature} label="Dean’s signature"/>
          </p>
          <p>የመጋዘን ሃላፊ / Issued by store manager {result.issued_by&&<strong className="store-print-official">{result.issued_by}</strong>}<PrintSignature source={signatures?.store_manager} label="Store manager’s signature"/></p>
        </div>
        <div className="store-print-seal-area">
          <span>ማህተም / Official seal</span>
          {deanMarks?<img className="store-print-seal" src={deanMarks.seal} alt="Dean’s official seal"/>:<span className="store-print-seal-space"/>}
        </div>
      </div>
    </div>
}
