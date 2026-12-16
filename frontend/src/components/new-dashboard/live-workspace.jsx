'use client';
import {useState,useEffect} from 'react';
const root='/api/dashboard/live';
const card='rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-3';
const field='w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const button='rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs disabled:opacity-50';
const primary='rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white disabled:opacity-50';
const roles=['admin','developer','contributor','viewer'];
export function LiveWorkspace({memberships,request,onInventoryRefresh,canCreate}){
 const [id,setId]=useState(()=>memberships.find(m=>m.role==='owner')?.account_id??memberships[0]?.account_id??'');
 const selected=memberships.some(m=>m.account_id===id)?id:memberships[0]?.account_id;
 return <div className="space-y-4">{memberships.length>1&&<label className={card+' block text-xs'}>Workspace<select aria-label="Select workspace" className={field} value={selected} onChange={e=>setId(e.target.value)}>{memberships.map(m=><option key={m.account_id} value={m.account_id}>{m.account_name}</option>)}</select></label>}{selected?<WorkspaceDetails key={selected} accountId={selected} request={request} onInventoryRefresh={onInventoryRefresh}/>:<p className={card+' text-xs text-zinc-400'}>No workspace memberships found.</p>}{canCreate&&!memberships.some(m=>m.role==='owner')&&<CreateWorkspace request={request} onInventoryRefresh={onInventoryRefresh}/> }</div>;
}
function WorkspaceDetails({accountId,request,onInventoryRefresh}){
 const [snapshot,setSnapshot]=useState(null),[busy,setBusy]=useState(false),[stale,setStale]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[dialog,setDialog]=useState(null);
 async function load(signal){const result=await request(root+'?'+new URLSearchParams({section:'workspace',account:accountId}),{signal});if(result?.workspace?.id!==accountId)throw Error('Workspace unavailable.');if(!signal?.aborted){setSnapshot(result);setStale(false);}}
 useEffect(()=>{const c=new AbortController();load(c.signal).catch(e=>{if(!c.signal.aborted)setError(e.message||'Workspace unavailable.');});return()=>c.abort();},[accountId,request]);
 const w=snapshot?.workspace,team=snapshot?.team,owner=w?.role==='owner',caps=snapshot?.capabilities??{};
 const can=key=>!busy&&!stale&&caps[key]===true;
 const roleOptions=roles.filter(role=>owner||role!=='admin');
 const manageMember=m=>can('manageMember')&&!m.is_self&&m.role!=='owner'&&(owner||m.role!=='admin');
 const manageInvite=i=>owner||i.role!=='admin';
 const open=(action,target)=>{setError('');setNotice('');setDialog({action,target,name:w?.name??'',email:'',role:target?.role??'viewer',confirmation:'',code:''});};
 async function refresh(){if(busy)return;setBusy(true);setError('');try{await load();}catch(e){setError(e.message||'Workspace unavailable.');}finally{setBusy(false);}}
 async function submit(e){e.preventDefault();if(!dialog||busy||stale)return;
 const {action,target}=dialog;
 const cap=action==='role'||action==='remove'?'manageMember':action==='delete'?'removeWorkspace':action;
 if(!can(cap))return;
 if((action==='remove'||action==='revoke'||action==='transfer')&&dialog.confirmation!==target.email)return;
 if(action==='delete'&&dialog.confirmation!==w.name)return;
 const data=action==='rename'?{name:dialog.name.trim()}:action==='delete'?{confirmation_name:dialog.confirmation}:action==='transfer'?{member_id:target.id,confirm_email:dialog.confirmation,code:dialog.code}:action==='invite'?{email:dialog.email,role:dialog.role}:
 action==='role'?{member_id:target.id,role:dialog.role}:action==='remove'?{member_id:target.id,confirmation_email:dialog.confirmation}:
 {invitation_id:target.id,...(action==='revoke'?{confirmation_email:dialog.confirmation}:{})};
 setBusy(true);setError('');
 try{await request(root,{method:'POST',body:JSON.stringify({workspace_action:action,account_id:accountId,...data})});setDialog(null);
 if(action==='transfer'){window.location.assign('/login');return;}
 if(action==='rename'||action==='delete'){onInventoryRefresh?.();return;}
 setNotice(action==='invite'||action==='resend'?'Invitation sent.':'Workspace updated.');
 try{await load();}catch{setStale(true);setError('Change accepted. Refresh before making another change.');}
 }catch(e){setError(e.message||'Workspace update failed.');}finally{setBusy(false);}}
 const labels={rename:'Rename Workspace',invite:'Invite Member',role:'Change Member Role',remove:'Remove Member',resend:'Resend Invitation',revoke:'Revoke Invitation',delete:'Delete Workspace',transfer:'Transfer Ownership'};
 return <div className="space-y-4">
 {error&&!dialog&&<p role="alert" className={card+' text-xs text-rose-300'}>{error}</p>}
 {notice&&<p role="status" className={card+' text-xs text-emerald-300'}>{notice}</p>}
 {!w?<div className={card}><p className="text-xs text-zinc-400">{error?'Workspace unavailable.':'Loading workspace…'}</p><button className={button} disabled={busy} onClick={refresh}>Refresh Workspace</button></div>:<>
 <section className={card}><div className="flex flex-wrap justify-between gap-2 items-center"><div><h2 className="text-sm font-semibold">{w.name}</h2><p className="text-xs text-zinc-400">Workspace · {w.role}</p></div><div className="flex gap-2"><button className={button} disabled={!can('rename')} onClick={()=>open('rename')}>Rename Workspace</button><button className={button} disabled={busy} onClick={refresh}>Refresh Workspace</button></div></div>
 {owner&&<button className={button+' text-rose-300'} disabled={!can('removeWorkspace')} onClick={()=>open('delete')}>Delete Workspace</button>}<p className="text-xs text-zinc-400">Project creation: {w.project_allowance?.can_create===true?'Available':w.project_allowance?.can_create===false?'Limit reached':'Not reported'}</p></section>
 <section className={card}><div className="flex justify-between items-center"><h2 className="text-sm font-semibold">Team Members</h2><button className={primary} disabled={!can('invite')} onClick={()=>open('invite')}>Invite Member</button></div>
 {snapshot.teamStatus==='restricted'?<p className="text-xs text-zinc-400">Team administration requires workspace admin or owner access.</p>:!team?<p className="text-xs text-zinc-400">Team inventory unavailable.</p>:<>
 {!team.can_invite&&<p className="text-xs text-zinc-400">The backend does not currently permit team invitations for this workspace.</p>}
 <div className="overflow-x-auto"><table className="w-full text-xs text-left"><thead className="text-zinc-500"><tr><th className="p-2">Email</th><th className="p-2">Role</th><th className="p-2">Actions</th></tr></thead><tbody className="divide-y divide-zinc-800">{team.members.map(m=><tr key={m.id}><td className="p-2 break-all">{m.email}{m.is_self?' (you)':''}</td><td className="p-2">{m.role}</td><td className="p-2"><div className="flex gap-2"><button className={button} disabled={!manageMember(m)} onClick={()=>open('role',m)}>Change Role</button><button className={button+' text-rose-300'} disabled={!manageMember(m)} onClick={()=>open('remove',m)}>Remove</button>{owner&&!m.is_self&&m.role!=='owner'&&<button className={button} disabled={!can('transfer')} onClick={()=>open('transfer',m)}>Transfer Ownership</button>}</div></td></tr>)}</tbody></table></div></>}</section>
 {team&&<section className={card}><h2 className="text-sm font-semibold">Pending Invitations</h2>{!team.invitations.length?<p className="text-xs text-zinc-400">No pending invitations.</p>:<div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead className="text-zinc-500"><tr>{['Email','Role','Expires','Actions'].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead><tbody className="divide-y divide-zinc-800">{team.invitations.map(i=><tr key={i.id}><td className="p-2 break-all">{i.email}</td><td className="p-2">{i.role}</td><td className="p-2">{i.expires_at}</td><td className="p-2"><div className="flex gap-2"><button className={button} disabled={!can('resend')||!manageInvite(i)} onClick={()=>open('resend',i)}>Resend</button><button className={button+' text-rose-300'} disabled={!can('revoke')||!manageInvite(i)} onClick={()=>open('revoke',i)}>Revoke</button></div></td></tr>)}</tbody></table></div>}</section>}</>}
 {dialog&&<div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"><form role="dialog" aria-modal="true" aria-label={labels[dialog.action]} onSubmit={submit} className="w-full max-w-md rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-4"><h3 className="text-sm font-semibold">{labels[dialog.action]}</h3>
 {dialog.action==='rename'&&<label className="block text-xs space-y-1">Workspace Name<input className={field} required maxLength={120} value={dialog.name} onChange={e=>setDialog({...dialog,name:e.target.value})}/></label>}
 {dialog.action==='invite'&&<label className="block text-xs space-y-1">Email<input type="email" className={field} required maxLength={150} value={dialog.email} onChange={e=>setDialog({...dialog,email:e.target.value})}/></label>}
 {dialog.target&&<p className="text-xs text-zinc-400 break-all">{dialog.target.email}</p>}
 {(dialog.action==='invite'||dialog.action==='role')&&<label className="block text-xs space-y-1">Role<select aria-label="Role" className={field} value={dialog.role} onChange={e=>setDialog({...dialog,role:e.target.value})}>{roleOptions.map(role=><option key={role} value={role}>{role}</option>)}</select></label>}
 {dialog.action==='delete'&&<><p className="text-xs text-rose-300">Retire this entire workspace and its projects across both environments. Your personal account remains. Type the exact workspace name to confirm.</p><input aria-label="Confirm workspace name" className={field} required value={dialog.confirmation} onChange={e=>setDialog({...dialog,confirmation:e.target.value})}/></>}
 {dialog.action==='transfer'&&<><p className="text-xs text-zinc-400">The new owner must have an authenticator enabled and cannot own another active workspace. Both users will be signed out after transfer.</p><label className="block text-xs space-y-1">Confirm recipient email<input className={field} required value={dialog.confirmation} onChange={e=>setDialog({...dialog,confirmation:e.target.value})}/></label><label className="block text-xs space-y-1">Authenticator or recovery code<input className={field} type="password" autoComplete="one-time-code" minLength={6} maxLength={32} required value={dialog.code} onChange={e=>setDialog({...dialog,code:e.target.value})}/></label></>}
 {(dialog.action==='remove'||dialog.action==='revoke')&&<><p className="text-xs text-zinc-400">Type the email to confirm. This changes workspace access across environments.</p><input aria-label="Confirm email" className={field} required value={dialog.confirmation} onChange={e=>setDialog({...dialog,confirmation:e.target.value})}/></>}
 {error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button className={button} type="button" disabled={busy} onClick={()=>setDialog(null)}>Cancel</button><button type="submit" className={primary} disabled={busy||stale||((dialog.action==='remove'||dialog.action==='revoke'||dialog.action==='transfer')&&dialog.confirmation!==dialog.target.email)||(dialog.action==='delete'&&dialog.confirmation!==w.name)||(dialog.action==='transfer'&&dialog.code.trim().length<6)}>{dialog.action==='rename'?'Save Workspace':dialog.action==='invite'?'Send Invitation':dialog.action==='role'?'Save Role':dialog.action==='resend'?'Confirm Resend':dialog.action==='remove'?'Confirm Removal':dialog.action==='delete'?'Confirm Workspace Deletion':dialog.action==='transfer'?'Confirm Transfer':'Confirm Revocation'}</button></div></form></div>}
 </div>;
}

function CreateWorkspace({request,onInventoryRefresh}){
 const [draft,setDraft]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 async function create(e){e.preventDefault();if(!draft||busy||!draft.name.trim())return;
 setBusy(true);setError('');
 try{await request(root,{method:'POST',body:JSON.stringify({workspace_action:'create',name:draft.name.trim(),request_id:draft.requestId})});setDraft(null);onInventoryRefresh?.();}
 catch(e){setError(e.message||'Workspace creation failed. Retry the same request.');}
 finally{setBusy(false);}}
 return <section className={card}><h2 className="text-sm font-semibold">Create a workspace</h2><p className="text-xs text-zinc-400">One owned workspace per account. The backend provisions a default Production project.</p><button className={primary} disabled={busy||!!draft} onClick={()=>{setError('');setDraft({name:'',requestId:crypto.randomUUID(),submitted:false});}}>Create Workspace</button>
 {draft&&<div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"><form role="dialog" aria-modal="true" aria-label="Create Workspace" className="w-full max-w-md rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-4" onSubmit={e=>{setDraft(prev=>({...prev,submitted:true}));create(e);}}><h3 className="text-sm font-semibold">Create Workspace</h3><label className="block text-xs space-y-1">Workspace Name<input className={field} required maxLength={120} disabled={busy||draft.submitted} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>{error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button className={button} type="button" disabled={busy} onClick={()=>{setDraft(null);onInventoryRefresh?.();}}>Cancel</button><button type="submit" className={primary} disabled={busy||!draft.name.trim()}>{draft.submitted?'Retry Creation':'Create Workspace'}</button></div></form></div>}</section>;
}
