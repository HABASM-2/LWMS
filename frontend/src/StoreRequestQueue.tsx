import {useEffect, useState} from 'react'
import {api} from './lib/api'
import {StoreBadge} from './StoreLive'

type Bucket = 'new' | 'previous'
type Page<T> = {data:T[];meta:{total:number}}
const PAGE_SIZE = 25

export function useStoreRequestQueue<T>(storeId = 'all', enabled = true, liveRevision?: string) {
  const [bucket, setBucket] = useState<Bucket>('new')
  const [pages, setPages] = useState({new:0, previous:0})
  const [version, setVersion] = useState(0)
  const [result, setResult] = useState<{path:string;page?:Page<T>;error?:string}>()
  const page = pages[bucket]
  const query = new URLSearchParams({bucket, skip:String(page * PAGE_SIZE), limit:String(PAGE_SIZE)})
  if (storeId !== 'all') query.set('store_id', storeId)
  const path = `/store/requests?${query}`

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    api<Page<T>>(path, {signal:controller.signal}).then(data => {
      if (controller.signal.aborted) return
      const lastPage = Math.max(0, Math.ceil(data.meta.total / PAGE_SIZE) - 1)
      if (page > lastPage) {
        setPages(current => ({...current, [bucket]:lastPage}))
      } else {
        setResult({path, page:data})
      }
    }).catch(error => {
      if (!controller.signal.aborted) setResult(previous=>({path,page:previous?.path===path?previous.page:undefined,error:error.message}))
    })
    return () => controller.abort()
  }, [bucket, enabled, liveRevision, page, path, version])

  const current = result?.path === path ? result : undefined
  return {
    rows:current?.page?.data ?? [],
    total:current?.page?.meta.total ?? 0,
    error:current?.error,
    loading:!current,
    bucket, setBucket, page,
    setPage:(value:number) => setPages(current => ({...current, [bucket]:value})),
    resetPages:() => setPages({new:0, previous:0}),
    refresh:() => setVersion(current => current + 1),
  }
}

export function StoreRequestTabs({bucket, onChange, newCount=0}:{bucket:Bucket;onChange:(bucket:Bucket)=>void;newCount?:number}) {
  return <nav className="store-request-tabs" aria-label="Request queue">
    <button type="button" aria-pressed={bucket==='new'} onClick={()=>onChange('new')}>New requests <StoreBadge count={newCount} label="new requests"/></button>
    <button type="button" aria-pressed={bucket==='previous'} onClick={()=>onChange('previous')}>Previous requests</button>
  </nav>
}

export function StoreRequestPager({page,total,onChange}:{page:number;total:number;onChange:(page:number)=>void}) {
  const pages = Math.ceil(total / PAGE_SIZE)
  if (pages < 2) return null
  return <nav className="store-pages" aria-label="Request pages">
    <button type="button" disabled={page===0} onClick={()=>onChange(page-1)}>Previous page</button>
    <span>Page {page+1} of {pages}</span>
    <button type="button" disabled={page+1>=pages} onClick={()=>onChange(page+1)}>Next page</button>
  </nav>
}
