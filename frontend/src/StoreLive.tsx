import {useEffect, useState} from 'react'
import {api, API_URL} from './lib/api'

export type StoreLiveSummary = {
  revision:number
  new_requests:Record<string,number>
  stock_approvals:Record<string,number>
}

export type StoreLiveState = {
  summary?:StoreLiveSummary
  status:'connecting'|'live'|'polling'|'offline'
}

type WorkshopLiveSection = {revision:string;pending?:number}
type WorkspaceSummary = {
  store:StoreLiveSummary|null
  workshop:{equipment?:WorkshopLiveSection;maintenance?:WorkshopLiveSection;schedule?:WorkshopLiveSection}
}
type WorkspaceLiveState = {summary?:WorkspaceSummary;status:StoreLiveState['status']}

export function storeCount(counts?:Record<string,number>, storeId='all') {
  if (!counts) return 0
  return storeId==='all'?Object.values(counts).reduce((total,count)=>total+count,0):counts[storeId]??0
}

export function useWorkspaceLive(enabled:boolean, userId:number):WorkspaceLiveState {
  const [state,setState]=useState<WorkspaceLiveState>({status:'connecting'})
  useEffect(()=>{
    if(!enabled)return
    setState({status:'connecting'})
    const token=localStorage.getItem('lwms_token')
    if(!token){setState({status:'offline'});return}
    const url = new URL(`${API_URL}/live`,window.location.href)
    url.protocol = url.protocol==='https:'?'wss:':'ws:'
    const controller=new AbortController()
    let socket:WebSocket|undefined
    let reconnect:number|undefined
    let heartbeat:number|undefined
    let polling:number|undefined
    let delay=2000
    let stopped=false
    let connected=false

    async function poll(){
      try {
        const summary=await api<WorkspaceSummary>('/live-summary',{signal:controller.signal,cache:'no-store'})
        if(!stopped&&!connected)setState({summary,status:'polling'})
      } catch {
        if(!stopped&&!connected)setState(previous=>({...previous,status:'offline'}))
      }
    }

    function fallback(){
      if(polling===undefined){
        void poll()
        polling=window.setInterval(()=>void poll(),8000)
      }
    }

    function armHeartbeat(){
      window.clearTimeout(heartbeat)
      heartbeat=window.setTimeout(()=>socket?.close(),35000)
    }

    function connect(){
      if(stopped)return
      try { socket=new WebSocket(url) } catch { fallback();return }
      heartbeat=window.setTimeout(()=>socket?.close(),6000)
      socket.onopen=()=>socket?.send(token!)
      socket.onmessage=event=>{
        let summary:WorkspaceSummary
        try { summary=JSON.parse(event.data) } catch { socket?.close();return }
        if(!summary||!summary.workshop||!('store' in summary)){socket?.close();return}
        connected=true
        delay=2000
        window.clearInterval(polling)
        polling=undefined
        armHeartbeat()
        setState({summary,status:'live'})
      }
      socket.onclose=event=>{
        window.clearTimeout(heartbeat)
        if(stopped)return
        connected=false
        fallback()
        if(event.code!==1008){
          reconnect=window.setTimeout(connect,delay)
          delay=Math.min(delay*2,30000)
        }
      }
    }

    connect()
    return ()=>{
      stopped=true
      controller.abort()
      window.clearTimeout(reconnect)
      window.clearTimeout(heartbeat)
      window.clearInterval(polling)
      socket?.close()
    }
  },[enabled,userId])
  return enabled?state:{status:'offline'}
}

export function StoreBadge({count,label}:{count:number;label:string}) {
  return count>0?<span className="store-count-badge" aria-label={`${count} ${label}`}>{count>99?'99+':count}</span>:null
}

export function StoreLiveStatus({status,count}:{status:StoreLiveState['status'];count:number}) {
  const text={connecting:'Connecting',live:'Live updates',polling:'Auto-refreshing',offline:'Updates unavailable'}[status]
  return <p className="store-live-status" data-status={status} aria-live="polite">
    {text}{count>0&&` · ${count} new ${count===1?'request':'requests'}`}
  </p>
}
