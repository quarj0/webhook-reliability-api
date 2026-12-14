"use client";

import { useEffect,useRef,useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { hasPreviewCapability,parseDeliveryPreview,previewRequest,type PreviewResult } from "@/lib/delivery-preview";

type Props={projectId:string;format:string;mapping:string};

export function DeliveryPayloadPreview(props:Props) {
  const {projectId}=props;
  const [availableFor,setAvailableFor]=useState<string|null>(null);
  useEffect(()=>{
    let active=true;
    void boundedBackendRead(
      signal=>fetch("/api/projects/"+projectId+"/delivery-preview",{signal,cache:"no-store"}),
      r=>r.json(),6000,
    ).then(result=>{
      if(active)setAvailableFor(result?.ok&&hasPreviewCapability(result.data)?projectId:null);
    });
    return ()=>{active=false;};
  },[projectId]);
  if(availableFor!==projectId)return null;
  return <PreviewEditor key={projectId} {...props}/>;
}

function PreviewEditor({projectId,format,mapping}:Props) {
  const [sample,setSample]=useState(JSON.stringify({status:"paid",order_id:"example-123",amount:25},null,2));
  const [eventType,setEventType]=useState("order.completed");
  const [result,setResult]=useState<{request:string;data:PreviewResult}|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const pending=useRef(false);
  const raw=previewRequest(format,mapping,eventType,sample);
  const current=result&&result.request===raw?result.data:null;
  async function preview() {
    if(pending.current||!raw)return;
    pending.current=true;setBusy(true);setError("");setResult(null);
    try {
      const response=await boundedBackendRead(signal=>fetch("/api/projects/"+projectId+"/delivery-preview",{
        method:"POST",headers:{"Content-Type":"application/json"},body:raw,signal,
      }),r=>r.json(),7000);
      const parsed=parseDeliveryPreview(response?.data);
      if(!response?.ok||!parsed||parsed.payload_format!==format) {
        setError(response?.status===404?"Payload preview is unavailable for this project or backend.":"Preview failed. Check the sample and field map, then retry.");
        return;
      }
      setResult({request:raw,data:parsed});
    } finally {pending.current=false;setBusy(false);}
  }
  return <form className="workspace-full delivery-setup-widget space-y-3" onSubmit={event => { event.preventDefault(); void preview(); }}>
    <h3>Preview delivery payload</h3>
    <p className="workspace-muted text-sm">Use synthetic data only. Preview the rendered JSON with example event metadata. This does not send a webhook, save settings, create an event or consume your event allowance.</p>
    <label className="workspace-field"><span>Sample event type</span><input value={eventType} maxLength={160} onChange={e=>{setEventType(e.target.value);setError("");}} /></label>
    <label className="workspace-field"><span>Sample JSON payload</span><textarea className="workspace-contract-json" rows={6} spellCheck={false} maxLength={16384} value={sample} onChange={e=>{setSample(e.target.value);setError("");}} /></label>
    <button type="submit" className="workspace-button workspace-button-alt" disabled={busy||!raw}>{busy?"Rendering…":"Preview JSON"}</button>
    {!raw&&<p role="status" className="workspace-muted">Provide valid JSON and event type within the preview size limit.</p>}
    {error&&<p role="alert">{error}</p>}
    {result&&!current&&<p role="status" className="workspace-muted">Inputs changed. Generate a new preview.</p>}
    {current&&<div><p className="workspace-muted text-sm">{current.bytes.toLocaleString()} UTF-8 bytes · exact rendered body</p><pre className="whitespace-pre-wrap break-all max-h-96 overflow-auto">{current.body}</pre></div>}
  </form>;
}
