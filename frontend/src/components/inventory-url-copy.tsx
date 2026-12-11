"use client";
import { CopyIconButton } from "@/components/copy-icon-button";
export function InventoryUrlCopy({url}:{url:string}){
  return <div className="hs-copy-row"><code aria-label="Incoming webhook URL">{url}</code><CopyIconButton value={url} label="Copy webhook URL"/></div>;
}
