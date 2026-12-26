/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import {useState, useRef, useEffect} from 'react';
import {accountSupportHeader, accountSupportValue} from '@/lib/dashboard-support-scope';
import { liveRequest } from "./live-dashboard-api";
import { SupportProjectActions } from "../support-project-actions";
import { Sparkles } from 'lucide-react';
import { SupportTickets } from './support-tickets';

export function SupportSection({
  live, supportReply: previewReply, supportPrompt: previewPrompt, setSupportPrompt: previewSetPrompt, setSupportReply, activeProject, activeEnvironment, events, autoReplayEnabledCount, endpoints, supportTickets, setSupportTickets, activeProjectId,
}) {
  const [question,setQuestion] = useState("");
  const [answer,setAnswer] = useState("Ask about webhook delivery, retries or signature verification.");
  const [busy,setBusy] = useState(false);
  const [history,setHistory]=useState(null);
  const [messageId,setMessageId]=useState("");
  const [notice,setNotice]=useState("");
  const [actions,setActions]=useState(false);
  const [news,setNews]=useState([]);
  const headers={[accountSupportHeader]:accountSupportValue};
  useEffect(()=>{
    if(!live)return;
    const controller=new AbortController();
    liveRequest("/api/support/announcements",{signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted && Array.isArray(data.announcements))setNews(data.announcements);
    }).catch(()=>{});
    return ()=>controller.abort();
  },[live]);
  function startConversation(){conversation.current=undefined;setHistory(null);setQuestion("");setAnswer("Ask a new question.");setNotice("");setMessageId("");}
  async function readHistory(id){
    if(busy)return;
    setBusy(true);
    setNotice("");
    try{
      const result=await liveRequest("/api/support/ai?"+(id?"conversation="+encodeURIComponent(id):"history=1"),{headers});
      if(!id){
        if(!Array.isArray(result.conversations))throw Error();
        setHistory(result.conversations);
      }else{
        if(result.conversation!==id||!Array.isArray(result.messages))throw Error();
        conversation.current=id;
        setAnswer(result.messages.map(m=>(m.role==="user"?"You":"Assistant")+" — "+m.content).join("\n\n"));
        const last=result.messages.at(-1);
        setMessageId(last?.role==="assistant"?last.id:"");
        setHistory(null);
      }
    }catch{setNotice("Could not load conversation history.");}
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
  const conversation = useRef();
  useEffect(()=>()=>request.current?.abort(),[]);
  const supportPrompt = live ? question : previewPrompt;
  const supportReply = live ? answer : previewReply;
  const setSupportPrompt = live ? setQuestion : previewSetPrompt;
  async function ask() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setNotice("");setMessageId("");setHistory(null);
    setBusy(true);
    try {
      const response = await fetch("/api/support/ai", {
        method:"POST", headers:{"Content-Type":"application/json",[accountSupportHeader]:accountSupportValue},
        body:JSON.stringify({message:question.trim(),conversation:conversation.current}),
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
          if (event === "start" && typeof data.conversation === "string") conversation.current=data.conversation;
          if (event === "delta" && typeof data.text === "string") {
            reply += data.text;
            setAnswer(reply);
          }
        }
        if (part.done) break;
      }
      if (!reply) throw Error();
      setQuestion("");
    } catch {
      setAnswer("Could not complete the answer. Try again or create a support ticket.");
    } finally {
      request.current=null;
      setBusy(false);
    }
  }
  return (
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                    <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                      <div className="flex items-center gap-2">
                        <Sparkles className="w-4 h-4 text-indigo-400" />
                        <h2 className="text-sm font-semibold text-zinc-100">
                          HookStride AI Diagnostics Assistant
                        </h2>
                      </div>
                      <div className="p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 text-xs text-zinc-300 leading-relaxed whitespace-pre-wrap break-words">
                        {supportReply}
                      </div>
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
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60"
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
                          <button disabled={busy} onClick={()=>history?setHistory(null):void readHistory()}>Conversation history</button>
                          <button disabled={busy} onClick={startConversation}>New conversation</button>
                          {messageId&&<>{[true,false].map(value=><button key={String(value)} disabled={busy} onClick={()=>void rate(value)}>{value?"Helpful":"Not helpful"}</button>)}</>}
                          {activeProjectId&&!actions&&<button onClick={()=>setActions(true)}>Project actions</button>}
                        </div>
                        {notice&&<p role="status">{notice}</p>}
                        {history&&<div className="max-h-48 overflow-auto">{history.length===0?"No saved conversations.":history.map(item=><button className="block py-2 text-left text-indigo-300" disabled={busy} key={item.conversation} onClick={()=>void readHistory(item.conversation)}>{item.title}</button>)}</div>}
                        {actions&&activeProjectId&&<SupportProjectActions key={activeProjectId} projectId={activeProjectId} onBack={()=>setActions(false)}/>}
                        {news.map(item=><details key={item.id} className="rounded-lg border border-zinc-800 p-3"><summary className="cursor-pointer">{item.title}</summary><p className="mt-2 whitespace-pre-wrap">{item.message}</p></details>)}
                      </div>}
                      {live && <a className="text-xs text-indigo-300 underline" href="/docs">Documentation</a>}
                    </div>

                    <SupportTickets live={live}
                      key={activeEnvironment}
                      tickets={supportTickets}
                      setTickets={setSupportTickets}
                      projectId={activeProjectId}
                      environment={activeEnvironment}
                    />
                  </div>
  );
}
