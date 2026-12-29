/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import {useState, useRef, useEffect} from 'react';
import {accountSupportHeader, accountSupportValue} from '@/lib/dashboard-support-scope';
import { liveRequest } from "./live-dashboard-api";

import { SupportMarkdown } from "../support-markdown";
import { Sparkles } from 'lucide-react';
import { SupportTickets } from './support-tickets';

const pages = {
  logs:"Delivery Inspector", destinations:"Destinations", sources:"Inbound Sources",
  "test-studio":"Test Webhook Studio", dlq:"DLQ & Auto-Replay", workspace:"Workspace & Team",
  projects:"Projects", billing:"Billing & Quota", security:"API Keys & Security",
  alerts:"Alerts & Issues", routing:"Routing & Transforms", portal:"Customer Portal",
  account:"Account Settings", overview:"Overview",
};

function DashboardAnswer({content,navigate,contact}){
  const clean=content.replace(/\[([^\]]+)\]\([^)]+\)/g,"$1");
  const targets=new Set(Object.keys(pages).filter(key=>clean.includes(pages[key])));
  if(/delivery|attempt|HTTP [45]\d\d/i.test(clean)) targets.add("logs");
  if(/replay/i.test(clean)) targets.add("dlq");
  if(/billing|quota|upgrade/i.test(clean)) targets.add("billing");
  if(/api keys?/i.test(clean)) targets.add("security");
  if(/destination/i.test(clean)) targets.add("destinations");
  if(/inbound source/i.test(clean)) targets.add("sources");
  return <><SupportMarkdown content={clean}/>
    <div className="flex flex-wrap gap-3 text-indigo-300">
      {[...targets].map(key=><button key={key} type="button" onClick={()=>navigate(key)}>{pages[key]}</button>)}
      {clean.includes("Contact support below")&&<button type="button" onClick={contact}>Contact support</button>}
    </div></>;
}

export function SupportSection({
  actor,session,navigate,
  projects, selectProject, live, supportReply: previewReply, supportPrompt: previewPrompt, setSupportPrompt: previewSetPrompt, setSupportReply, activeProject, activeEnvironment, events, autoReplayEnabledCount, endpoints, supportTickets, setSupportTickets, activeProjectId,
}) {
  const [contact,setContact]=useState(false);
  const scopeKey=JSON.stringify([actor,activeEnvironment,activeProjectId]);
  const [question,setQuestion] = useState("");
  const [answer,setAnswer] = useState("Ask about webhook delivery, retries or signature verification.");
  const [busy,setBusy] = useState(false);
  const [history,setHistory]=useState(null);
  const [messageId,setMessageId]=useState("");
  const [notice,setNotice]=useState("");
  const [menu,setMenu]=useState("");
  const [news,setNews]=useState([]);
  const scope=activeProjectId ? {project_id:activeProjectId} : {};
  const headers=activeProjectId ? {} : {[accountSupportHeader]:accountSupportValue};
  const transcript=useRef([]);
  const bottom=useRef(null);
  useEffect(()=>{if(live&&bottom.current)bottom.current.scrollTop=bottom.current.scrollHeight;},[answer,live]);
  const generation=useRef(0);
  const conversation = useRef();
  const threadId = useRef();
  function format(messages){
    return messages.map(m=>(m.role==="user"?"You":"Assistant")+" — "+m.content).join("\n\n");
  }
  async function recents(){
    const version=++generation.current;
    try{
      const params=new URLSearchParams({history:"1",...scope});
      const data=await liveRequest("/api/support/ai?"+params,{headers});
      if(!Array.isArray(data.conversations))throw Error();
      if(version===generation.current)setHistory(data.conversations);
    }catch{if(version===generation.current)setHistory(false);}
  }
  async function load(id){
    const params=new URLSearchParams({conversation:id,...scope});
    const result=await liveRequest("/api/support/ai?"+params,{headers});
    if(result.conversation!==id||!Array.isArray(result.messages)||
      (result.project_id??null)!==(activeProjectId||null))throw Error();
    return result;
  }
  function link(id){
    const url=new URL("/dashboard",location.origin);
    url.searchParams.set("section","support");
    url.searchParams.set("mode",activeEnvironment.toLowerCase());
    url.hash=new URLSearchParams({conversation:id,...scope}).toString();
    return url.href;
  }
  async function manage(item,action){
    const id=item.conversation;
    setMenu("");
    if(action==="delete"&&!window.confirm("Delete this conversation permanently?"))return;
    if(action==="share"&&!window.confirm("Share a copy of this transcript? It may contain private project details."))return;
    setBusy(true);setNotice("");
    try{
      if(action==="delete"){
        await liveRequest("/api/support/ai",{method:"DELETE",headers,body:JSON.stringify({...scope,conversation:id})});
        if(conversation.current===id||(item.id&&threadId.current===item.id))startConversation();
        await recents();
        setNotice("Conversation deleted.");
      }else if(action==="copy"){
        await navigator.clipboard.writeText(link(id));
        setNotice("Private link copied. Open it with your account and this project.");
      }else{
        const text=format((await load(id)).messages);
        if(navigator.share)await navigator.share({title:item.title,text});
        else {await navigator.clipboard.writeText(text);setNotice("Transcript copied for sharing.");}
      }
    }catch(error){if(error.name!=="AbortError")setNotice("Could not "+action+" this conversation.");}
    finally{setBusy(false);}
  }
  useEffect(()=>{
    if(!live)return;
    const hash=new URLSearchParams(location.hash.slice(1));
    const id=hash.get("conversation") || session?.threads.get(scopeKey);
    const project=hash.get("project_id");
    if(id&&project&&project!==activeProjectId&&selectProject&&projects?.some(p=>p.id===project)){
      selectProject(project);
      return;
    }
    void recents();
    if(id){
      if(hash.has("conversation")) window.history.replaceState(window.history.state,"",location.pathname+location.search);
      void readHistory(id);
    }
  },[live,activeProjectId]);
  useEffect(()=>{
    if(!live)return;
    const controller=new AbortController();
    liveRequest("/api/support/announcements",{signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted && Array.isArray(data.announcements))setNews(data.announcements);
    }).catch(()=>{});
    return ()=>controller.abort();
  },[live]);
  function startConversation(){session?.threads.delete(scopeKey);conversation.current=undefined;threadId.current=undefined;transcript.current=[];setMenu("");setQuestion("");setAnswer("Ask a new question.");setNotice("");setMessageId("");}
  async function readHistory(id){
    if(busy)return;
    setBusy(true);
    setNotice("");
    try{
      const result=await load(id);
      session?.threads.set(scopeKey,id);conversation.current=id;threadId.current=result.id;
      transcript.current=result.messages;
      setAnswer(transcript.current);
      setQuestion("");setMenu("");
      const last=result.messages.at(-1);
      setMessageId(last?.role==="assistant"?last.id:"");
    }catch{setNotice("Conversation unavailable. Check the account and selected project.");}
    finally{setBusy(false);}
  }
  async function rate(helpful){
    if(!messageId||busy)return;
    setBusy(true);
    try{
      await liveRequest("/api/support/feedback",{method:"POST",headers,body:JSON.stringify({conversation:conversation.current,message_id:messageId,helpful})});
      setMessageId("");
      setNotice("Feedback received.");
    }catch{setNotice("Could not save feedback.");}
    finally{setBusy(false);}
  }
  const request = useRef(null);
  useEffect(()=>()=>request.current?.abort(),[]);
  const supportPrompt = live ? question : previewPrompt;
  const supportReply = live ? answer : previewReply;
  const setSupportPrompt = live ? setQuestion : previewSetPrompt;
  async function ask() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setNotice("");setMessageId("");
    const turns=[...transcript.current,{role:"user",content:question.trim()}];
    const withReply=(content)=>[...turns,{role:"assistant",content}];
    setAnswer(withReply("…"));
    setBusy(true);
    try {
      const response = await fetch("/api/support/ai", {
        method:"POST", headers:{"Content-Type":"application/json",...headers},
        body:JSON.stringify({...scope,dashboard_section:session && session.project===activeProjectId ? pages[session.section] : undefined,guidance_only:true,message:question.trim(),conversation:conversation.current}),
        signal:AbortSignal.any([controller.signal,AbortSignal.timeout(60000)])
      });
      if (!response.ok || !response.body) throw Error();
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "", reply = "";
      while (true) {
        const part = await reader.read();
        buffer += part.done ? "\n\n" : part.value;
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop();
        for (const frame of frames) {
          const event = frame.match(/^event:\s*(\w+)/m)?.[1];
          const line = frame.match(/^data: *(.*)$/m)?.[1];
          if (!line) continue;
          const data = JSON.parse(line);
          if (event === "done" && typeof data.id === "string")setMessageId(data.id);
          if (event === "error") throw Error();
          if (event === "start" && typeof data.conversation === "string") {session?.threads.set(scopeKey,data.conversation);conversation.current=data.conversation;threadId.current=data.id;}
          if (event === "delta" && typeof data.text === "string") {
            reply += data.text;
            setAnswer(withReply(reply));
          }
        }
        if (part.done) break;
      }
      if (!reply) throw Error();
      transcript.current=withReply(reply);
      void recents();
      setQuestion("");
    } catch {
      setAnswer(transcript.current);setNotice("Could not complete the answer. Try again.");
    } finally {
      request.current=null;
      setBusy(false);
    }
  }
  return (
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                    <div className="min-w-0 lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                      <div className="flex items-center gap-2">
                        <Sparkles className="w-4 h-4 text-indigo-400" />
                        <h2 className="text-sm font-semibold text-zinc-100">
                          HookStride AI Diagnostics Assistant
                        </h2>
                      </div>
                      <div ref={bottom} aria-live="polite" className="hs-dashboard-support-answer max-h-[55vh] overflow-y-auto p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 text-xs text-zinc-300 leading-relaxed whitespace-pre-wrap break-words">
                        {Array.isArray(supportReply) ? supportReply.map((turn,index)=>(
                          <article key={index} className="py-3 first:pt-0 last:pb-0 border-b last:border-0 border-zinc-800">
                            <h3 className="font-semibold mb-1.5 text-zinc-100">{turn.role==="user"?"You":"Assistant"}</h3>
                            {turn.role==="user"?turn.content:live?<DashboardAnswer content={turn.content} navigate={navigate} contact={()=>setContact(true)}/>:<SupportMarkdown content={turn.content}/>}
                          </article>
                        )) : supportReply}

                      </div>
                      {contact && <div className="fixed inset-0 z-40 bg-black/75 flex items-center justify-center">
                        <div role="dialog" aria-label="Contact support" className="w-full max-w-lg max-h-[85vh] overflow-auto rounded-xl bg-[#111113] p-4">
                          <button className="text-indigo-300 mb-2" onClick={()=>setContact(false)}>Back to conversation</button>
                          <SupportTickets live projectId={activeProjectId} environment={activeEnvironment}/>
                        </div>
                      </div>}
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          if (!supportPrompt.trim()) return;
                          if (live) return void ask();
                          setSupportReply(
                            `Diagnostic summary for "${supportPrompt}": Project "${
                              activeProject?.name || "Workspace"
                            }" is running in ${activeEnvironment} mode with ${events.length} indexed events and ${autoReplayEnabledCount}/${endpoints.length} endpoints opted into Auto-Replay.`,
                          );
                          setSupportPrompt("");
                        }}
                        className="flex gap-2"
                      >
                        <input
                          type="text"
                          disabled={busy} maxLength={1200} value={supportPrompt}
                          onChange={(e) => setSupportPrompt(e.target.value)}
                          placeholder="Ask about delivery errors, auto-replay policies, HMAC verification..."
                          className="min-w-0 flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                        />
                        <button
                          type="submit" disabled={busy}
                          className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                        >
                          Ask AI
                        </button>
                      </form>
                      {live && <div className="space-y-3 text-xs">
                        <div className="flex flex-wrap gap-3 text-indigo-300">
                          {messageId&&<>{[true,false].map(value=><button key={String(value)} disabled={busy} onClick={()=>void rate(value)}>{value?"Helpful":"Not helpful"}</button>)}</>}
                        </div>
                        {notice&&<p role="status">{notice}</p>}
                        {news.map(item=><details key={item.id} className="rounded-lg border border-zinc-800 p-3"><summary className="cursor-pointer">{item.title}</summary><p className="mt-2 whitespace-pre-wrap">{item.message}</p></details>)}
                      </div>}
                      {live && <a className="text-xs text-indigo-300 underline" href="/docs">Documentation</a>}
                    </div>

                    {live?<section aria-label="Conversation history" className="min-w-0 rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3 text-xs">
                      <div className="flex justify-between items-center gap-2">
                        <h2 className="font-semibold text-sm">Recents</h2>
                        <button disabled={busy} onClick={startConversation} className="text-indigo-300 hover:underline">+ New chat</button>
                      </div>
                      {history===null?<div className="h-12 rounded bg-zinc-800 motion-safe:animate-pulse"/>:
                        history===false?<button onClick={recents}>Retry loading conversations</button>:
                        !history.length?<p className="text-zinc-400">No saved conversations.</p>:
                        history.map(item=><div key={item.conversation} className="rounded-lg hover:bg-zinc-800/60">
                          <div className="flex items-center">
                            <button disabled={busy} className="truncate flex-1 p-2 text-left" onClick={()=>readHistory(item.conversation)}>{item.title}</button>
                            <button disabled={busy} aria-label={"More options for "+item.title} aria-expanded={menu===item.conversation} className="px-3 py-2" onClick={()=>setMenu(menu===item.conversation?"":item.conversation)}>•••</button>
                          </div>
                          {menu===item.conversation&&<div className="flex flex-wrap gap-3 p-2 text-indigo-300">
                            <button disabled={busy} onClick={()=>manage(item,"copy")}>Copy link</button>
                            <button disabled={busy} onClick={()=>manage(item,"share")}>Share</button>
                            <button disabled={busy} className="text-rose-400" onClick={()=>manage(item,"delete")}>Delete</button>
                          </div>}
                        </div>)}
                    </section>:<SupportTickets live={live}
                      key={activeEnvironment}
                      tickets={supportTickets}
                      setTickets={setSupportTickets}
                      projectId={activeProjectId}
                      environment={activeEnvironment}
                    />}
                  </div>
  );
}
