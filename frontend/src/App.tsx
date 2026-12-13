import { useEffect, useState } from 'react'
import type { FormEvent, MouseEvent, ReactNode } from 'react'
import { api } from './lib/api'
import { ManagementModule } from './ManagementModule'
import { RoleEquipment,RoleMaintenance } from './RoleModules'
import type { SessionUser } from './RoleModules'
import { RoleOverview } from './RoleOverview'
import { ScheduleModule } from './ScheduleModule'
import { ProjectsModule } from './ProjectsModule'
import { PublicProjectApplication,PublicScheduleBoard } from './PublicPortal'
import { PublicStore } from './PublicStore'
import { StoreModule } from './StoreModule'
import {DeanSettings} from './DeanSettings'
import {StoreBadge,storeCount,StoreLiveStatus,useWorkspaceLive} from './StoreLive'
import type { PublicSchedule } from './PublicPortal'
import './App.css'
import './login.css'
import './admin.css'
import './management.css'
import './layout.css'
import './sidebar.css'
import './shell.css'
import './public-entry.css'
import './readability.css'
import './workshop-layout.css'

type User=SessionUser
type IconName='overview'|'people'|'equipment'|'maintenance'|'schedule'|'projects'|'reports'|'logout'|'menu'|'close'
type Route={path:string;label:string;icon:IconName;roles?:string[]}
const routes:Route[]=[
  {path:'/overview',label:'Overview',icon:'overview'},
  {path:'/people-facilities',label:'People & Facilities',icon:'people',roles:['dean','coordinator','super_admin']},
  {path:'/equipment',label:'Equipment',icon:'equipment',roles:['dean','coordinator','super_admin','laboratory_manager','workshop_manager','lab_admin']},
  {path:'/store',label:'Materials store',icon:'equipment',roles:['dean','store_controller','super_admin','store_manager','chair']},
  {path:'/maintenance',label:'Maintenance',icon:'maintenance',roles:['dean','coordinator','super_admin','laboratory_manager','workshop_manager','lab_admin','maintainer']},
  {path:'/schedule',label:'Schedule',icon:'schedule',roles:['dean','coordinator','super_admin','lab_admin','lecturer']},
  {path:'/projects',label:'Projects',icon:'projects',roles:['dean']},
  {path:'/dean-settings',label:'Dean settings',icon:'people',roles:['dean']},
]
const pathNow=()=>window.location.pathname==='/'?'/overview':window.location.pathname
const roleTitle=(user:User)=>user.role_names.includes('super_admin')?'System administrator':user.role_names.includes('store_manager')?'Store manager':user.role_names.includes('store_controller')?'Materials store controller':user.role_names.includes('coordinator')?'Workshop & lab controller':(user.role_names[0]??'user').replaceAll('_',' ')
const displayName=(user:User)=>user.role_names.includes('super_admin')&&/legacy/i.test(user.full_name)?'System Administrator':user.full_name
function navigate(path:string){history.pushState(null,'',path);dispatchEvent(new Event('popstate'))}
function followRoute(event:MouseEvent<HTMLAnchorElement>,path:string){
  if(event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return
  event.preventDefault();navigate(path)
}
function Icon({name,size=19}:{name:IconName;size?:number}){const icons:Record<IconName,ReactNode>={overview:<><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,people:<><path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M8.5 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M17 11l2 2 4-4"/></>,equipment:<><path d="m3 7 9-4 9 4-9 4-9-4Z"/><path d="m3 7 9 4 9-4v10l-9 4-9-4V7M12 11v10"/></>,maintenance:<path d="M14.7 6.3a4 4 0 0 0-5 5L3 18l3 3 6.7-6.7a4 4 0 0 0 5-5l-3.1 3.1-2.3-2.3 2.4-3.8Z"/>,schedule:<><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/></>,projects:<path d="M3 6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>,reports:<><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></>,logout:<><path d="M10 17l5-5-5-5M15 12H3M15 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4"/></>,menu:<path d="M4 7h16M4 12h16M4 17h16"/>,close:<path d="m6 6 12 12M18 6 6 18"/>};return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{icons[name]}</svg>}
function Brand(){return <div className="shell-brand"><div className="shell-logo"><span/><span/><span/></div><div><strong>BiT FMIE LWMS</strong><small>LWMS PORTAL</small></div></div>}
function Login({done}:{done:(user:User)=>void}){const[email,setEmail]=useState(''),[password,setPassword]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);async function submit(event:FormEvent){event.preventDefault();setBusy(true);setError('');try{const token=await api<{access_token:string}>('/auth/login',{method:'POST',body:JSON.stringify({email,password})});localStorage.setItem('lwms_token',token.access_token);done(await api<User>('/auth/me'))}catch(value){setError(value instanceof Error?value.message:'Unable to sign in')}finally{setBusy(false)}}return <main className="login-page refined-login"><section className="login-panel"><Brand/><div className="login-copy"><p className="eyebrow">LABORATORY & WORKSHOP MANAGEMENT</p><h1>Welcome back</h1>{new URLSearchParams(window.location.search).get('databaseReset')==='complete'&&<p role="status">LWMS was reset. Sign in again with your Dean account.</p>}{new URLSearchParams(window.location.search).get('databaseReset')==='uploads-pending'&&<p role="alert">The database was reset. Some retired upload files still need cleanup. Sign in again to retry the reset.</p>}<p>Sign in to continue managing facilities, resources, teams, and maintenance workflows.</p></div><form className="login-form" onSubmit={submit} autoComplete="off"><label>Email address<input type="email" value={email} onChange={event=>setEmail(event.target.value)} autoComplete="off" required/></label><label>Password<input type="password" value={password} onChange={event=>setPassword(event.target.value)} autoComplete="new-password" required/></label>{error&&<p className="login-error">{error}</p>}<button className="primary login-submit" disabled={busy}>{busy?'Signing in…':'Sign in to workspace'}<span>→</span></button></form></section><aside className="login-aside"><div><p className="eyebrow">CONTROL · TRACE · IMPROVE</p><h2>Every facility, resource, and decision in one workspace.</h2><p>Operational clarity for laboratories and workshops.</p></div><div className="login-features"><span>Role-based access</span><span>Audited workflows</span><span>Live inventory</span></div></aside></main>}
function ChangePassword({user,done,onLogout}:{user:User;done:(user:User)=>void;onLogout:()=>void}){const[error,setError]=useState(''),[busy,setBusy]=useState(false);async function submit(event:FormEvent<HTMLFormElement>){event.preventDefault();const data=new FormData(event.currentTarget),next=String(data.get('new_password')),confirm=String(data.get('confirm_password'));if(next!==confirm){setError('New passwords do not match');return}setBusy(true);setError('');try{await api('/auth/change-password',{method:'POST',body:JSON.stringify({current_password:data.get('current_password'),new_password:next})});done(await api<User>('/auth/me'))}catch(value){setError(value instanceof Error?value.message:'Unable to change password')}finally{setBusy(false)}}return <main className="login-page refined-login password-gate"><section className="login-panel"><Brand/><div className="login-copy"><p className="eyebrow">SECURE FIRST SIGN-IN</p><h1>Create your private password</h1><p>Hello {user.full_name}. You must replace the temporary password before reviewing your assigned facility and resources.</p></div><form className="login-form" onSubmit={submit}><label>Temporary password<input name="current_password" type="password" autoComplete="current-password" required/></label><label>New password<input name="new_password" type="password" minLength={8} autoComplete="new-password" required/></label><label>Confirm new password<input name="confirm_password" type="password" minLength={8} autoComplete="new-password" required/></label>{error&&<p className="login-error">{error}</p>}<button className="primary login-submit" disabled={busy}>{busy?'Securing account…':'Save password & continue'}<span>→</span></button><button type="button" className="secondary" onClick={onLogout}>Sign in with another account</button></form></section><aside className="login-aside"><div><p className="eyebrow">REQUIRED WORKFLOW</p><h2>Password first. Inventory review second. Operations third.</h2><p>Your actions and every resource revision are recorded for accountability.</p></div></aside></main>}
function Overview({user}:{user:User}){return <RoleOverview user={user}/>}
function Shell({user,onLogout}:{user:User;onLogout:()=>void}){const allowedRoutes=routes.filter(route=>!route.roles||route.roles.some(role=>user.role_names.includes(role)));const storeRoute=allowedRoutes.find(route=>route.path==='/store');const workspaceLive=useWorkspaceLive(allowedRoutes.some(route=>['/store','/equipment','/maintenance','/schedule'].includes(route.path)),user.id);const storeLive={summary:workspaceLive.summary?.store??undefined,status:workspaceLive.status};const workshop=workspaceLive.summary?.workshop;const storeNotifications=storeCount(storeLive.summary?.new_requests)+storeCount(storeLive.summary?.stock_approvals);const deanSettings=allowedRoutes.find(route=>route.path==='/dean-settings');const workshopRoutes=allowedRoutes.filter(route=>!['/store','/dean-settings'].includes(route.path));const storeOnly=Boolean(storeRoute)&&workshopRoutes.length===1;const defaultPath=storeOnly?'/store':'/overview';const initial=allowedRoutes.some(route=>route.path===pathNow())&&!(storeOnly&&pathNow()==='/overview')?pathNow():defaultPath;const savedZoom=Number(localStorage.getItem('lwms_content_zoom')||100);const[path,setPath]=useState(initial),[workshopsOpen,setWorkshopsOpen]=useState(workshopRoutes.some(route=>route.path===initial)),[mobile,setMobile]=useState(false),[logoutOpen,setLogoutOpen]=useState(false),[zoom,setZoom]=useState(Math.min(150,Math.max(90,savedZoom||100)));useEffect(()=>{localStorage.setItem('lwms_content_zoom',String(zoom))},[zoom]);useEffect(()=>{const update=()=>{const requested=pathNow();const nextPath=allowedRoutes.some(route=>route.path===requested)&&!(storeOnly&&requested==='/overview')?requested:defaultPath;setPath(nextPath);setWorkshopsOpen(workshopRoutes.some(route=>route.path===nextPath));setMobile(false)};addEventListener('popstate',update);return()=>removeEventListener('popstate',update)},[user.role_names.join('|')]);const current=allowedRoutes.find(route=>route.path===path)??allowedRoutes[0];const content=path==='/people-facilities'?<ManagementModule user={user}/>:path==='/equipment'?<RoleEquipment user={user} liveRevision={workshop?.equipment?.revision}/>:path==='/store'?<StoreModule user={user} live={storeLive}/>:path==='/maintenance'?<RoleMaintenance user={user} liveRevision={workshop?.maintenance?.revision} equipmentRevision={workshop?.equipment?.revision}/>:path==='/schedule'?<ScheduleModule user={user} liveRevision={workshop?.schedule?.revision}/>:path==='/projects'?<ProjectsModule user={user}/>:path==='/dean-settings'?<DeanSettings/>:<Overview user={user}/>;const name=displayName(user),initials=name.split(' ').map(value=>value[0]).join('').slice(0,2).toUpperCase(),roleLabel=roleTitle(user);return <div className="app-shell refined-shell"><aside className={mobile?'sidebar shell-sidebar open':'sidebar shell-sidebar'}><div className="sidebar-top"><Brand/><button className="mobile-close" aria-label="Close navigation" onClick={()=>setMobile(false)}><Icon name="close"/></button></div><div className="sidebar-navigation"><nav aria-label="Modules">
      {!storeOnly&&<>
        <button type="button" className={workshopRoutes.some(route=>route.path===path)?'nav-item selected':'nav-item'} aria-expanded={workshopsOpen} aria-controls="workshop-navigation" onClick={()=>setWorkshopsOpen(open=>!open)}>
          <Icon name="overview"/><span>Workshops & Labs</span>
          {!workshopsOpen&&<StoreBadge count={(workshop?.equipment?.pending??0)+(workshop?.maintenance?.pending??0)} label="workshop and lab items needing attention"/>}
        </button>
        {workshopsOpen&&<div className="shell-module-routes" id="workshop-navigation" aria-label="Workshops and labs operations">
          {workshopRoutes.map(route=><a href={route.path} className={path===route.path?'nav-item selected':'nav-item'} aria-current={path===route.path?'page':undefined} onClick={event=>followRoute(event,route.path)} key={route.path}>
            <Icon name={route.icon}/><span>{route.label}</span>{route.path==='/equipment'&&<StoreBadge count={workshop?.equipment?.pending??0} label="equipment items needing attention"/>}{route.path==='/maintenance'&&<StoreBadge count={workshop?.maintenance?.pending??0} label="maintenance items needing attention"/>}
          </a>)}
        </div>}
      </>}
      {storeRoute&&<a href="/store" className={path==='/store'?'nav-item selected':'nav-item'} aria-current={path==='/store'?'page':undefined} onClick={event=>followRoute(event,'/store')}>
        <Icon name={storeRoute.icon}/><span>Materials Store</span><StoreBadge count={storeNotifications} label="pending Materials Store actions"/>
      </a>}
      {deanSettings&&<a href={deanSettings.path} className={path===deanSettings.path?'nav-item selected':'nav-item'} aria-current={path===deanSettings.path?'page':undefined} onClick={event=>followRoute(event,deanSettings.path)}>
        <Icon name={deanSettings.icon}/><span>{deanSettings.label}</span>
      </a>}
    </nav><div className="content-zoom-control sidebar-zoom"><span>Body zoom {zoom}%</span><input aria-label="Content zoom" type="range" min="90" max="150" step="5" value={zoom} onChange={event=>setZoom(Number(event.target.value))}/><button type="button" onClick={()=>setZoom(100)}>Reset 100%</button></div></div><div className="sidebar-account"><div className="account-row"><div className="avatar">{initials}</div><div><b>{name}</b><small>{roleLabel}</small></div></div><button className="shell-logout" onClick={()=>setLogoutOpen(true)}><Icon name="logout" size={17}/>Sign out</button></div></aside>{mobile&&<button className="sidebar-scrim" aria-label="Close navigation" onClick={()=>setMobile(false)}/>}<main><header className="shell-header"><button className="mobile-menu" aria-label="Open navigation" aria-expanded={mobile} onClick={()=>setMobile(true)}><Icon name="menu"/></button><div className="page-title"><h1>{current.label}</h1></div></header><section className="content"><div className={path==='/store'?'content-zoom-frame':'content-zoom-frame workshop-workspace'} style={{zoom:zoom/100}}>{['/equipment','/maintenance','/schedule'].includes(path)&&<StoreLiveStatus status={workspaceLive.status} count={0}/>} {content}</div></section></main>{logoutOpen&&<div className="modal-backdrop"><div className="modal logout-modal"><div className="logout-icon"><Icon name="logout"/></div><h2>Sign out of LWMS?</h2><p className="confirm-copy">Your secure session will end. You can sign in again at any time.</p><div className="modal-actions"><button className="secondary" onClick={()=>setLogoutOpen(false)}>Stay signed in</button><button className="primary danger" onClick={onLogout}>Sign out</button></div></div></div>}</div>}
export default function App(){
  const[user,setUser]=useState<User|null>(null),[checking,setChecking]=useState(true),[publicPath,setPublicPath]=useState(pathNow()),[publicSchedules,setPublicSchedules]=useState<PublicSchedule[]>([])
  useEffect(()=>{const update=()=>setPublicPath(pathNow());addEventListener('popstate',update);return()=>removeEventListener('popstate',update)},[])
  useEffect(()=>{async function restore(){try{setPublicSchedules((await api<{data:PublicSchedule[]}>('/public/schedules')).data)}catch{setPublicSchedules([])}const token=localStorage.getItem('lwms_token');if(token){try{setUser(await api<User>('/auth/me'))}catch{localStorage.removeItem('lwms_token')}}setChecking(false)}void restore()},[])
  if(checking)return <div className="session-loading"><div className="session-spinner"/>Loading LWMS portal…</div>
  const logout=()=>{localStorage.removeItem('lwms_token');setUser(null);navigate('/login')}
  if(publicPath==='/store/request')return <PublicStore/>
  if(user?.must_change_password)return <ChangePassword user={user} done={setUser} onLogout={logout}/>
  if(user)return <Shell user={user} onLogout={logout}/>
  if(publicPath==='/apply-project')return <PublicProjectApplication/>
  if(publicPath==='/display')return <PublicScheduleBoard items={publicSchedules}/>
  return <><div className="login-public-links">{publicSchedules.length>0&&<button type="button" onClick={()=>navigate('/display')}>View live schedules</button>}<button type="button" onClick={()=>navigate('/apply-project')}>Apply for a project</button><button type="button" onClick={()=>navigate('/store/request')}>Request store materials</button></div><Login done={setUser}/></>
}


