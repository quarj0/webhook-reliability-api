"use client";
import { Copy, Check } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import toast from "react-hot-toast";

export function CopyIconButton({value,label,className="",autoFocus=false}:{value:string;label:string;className?:string;autoFocus?:boolean}) {
  const [copied,setCopied]=useState(false);
  const timer=useRef<ReturnType<typeof setTimeout>|null>(null);
  useEffect(()=>()=>{if(timer.current)clearTimeout(timer.current);},[]);
  async function copy(){
    try{
      await navigator.clipboard.writeText(value);
      setCopied(true);
      toast.success("Copied to clipboard.");
      if(timer.current)clearTimeout(timer.current);
      timer.current=setTimeout(()=>setCopied(false),1800);
    }catch{
      setCopied(false);
      toast.error("Clipboard unavailable. Select and copy the value manually.");
    }
  }
  return <button type="button" className={"hs-copy-icon "+className} aria-label={label} title={copied?"Copied":label} data-copied={copied} autoFocus={autoFocus} onClick={()=>void copy()}>{copied?<Check size={16} aria-hidden="true"/>:<Copy size={16} aria-hidden="true"/>}</button>;
}
