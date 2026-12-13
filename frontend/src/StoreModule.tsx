import type {SessionUser} from './RoleModules'
import {ChairDesk} from './ChairDesk'
import {StoreConsole} from './StoreConsole'
import type {StoreLiveState} from './StoreLive'

export function StoreModule({user,live}:{user:SessionUser;live:StoreLiveState}){
  const hasStoreManagement=user.role_names.some(role=>['dean','store_controller','super_admin','store_manager'].includes(role))
  return user.role_names.includes('chair')&&!hasStoreManagement?<ChairDesk live={live}/>:<StoreConsole user={user} live={live}/>
}
