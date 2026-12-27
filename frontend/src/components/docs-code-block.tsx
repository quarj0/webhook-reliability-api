"use client";
import {useState} from "react";
import {Copy,Check,X} from "lucide-react";

export function DocsCodeBlock({id,copyLabel="Copy code example",codeLabel="Code example",children}:{id:string;copyLabel?:string;codeLabel?:string;children:string}){
  const [state,setState]=useState<"idle"|"copied"|"failed">("idle");
  async function copy(){try{await navigator.clipboard.writeText(children);setState("copied");}catch{setState("failed");}}
  return <div className="docs-copy-box docs-copy-box-guide relative min-w-0">
    <pre className="guide-code overflow-x-auto rounded-lg p-4 pe-12" tabIndex={0} aria-label={codeLabel}><code id={id}>{children}</code></pre>
    <button type="button" className="docs-copy-icon docs-copy-inside absolute right-2 top-2 rounded-md border p-2" onClick={()=>void copy()}
      aria-label={copyLabel} title={state==="copied"?"Copied!":state==="failed"?"Could not copy":copyLabel}>
      {state==="copied"?<Check className="h-4 w-4"/>:state==="failed"?<X className="h-4 w-4"/>:<Copy className="h-4 w-4"/>}
    </button><span className="sr-only" role="status">{state==="copied"?"Copied":state==="failed"?"Could not copy. Select and copy manually.":""}</span>
  </div>;
}
