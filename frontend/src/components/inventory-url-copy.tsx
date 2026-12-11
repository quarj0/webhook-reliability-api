import { CopyIcon } from "@/components/copy-icon";

export function InventoryUrlCopy({ url }: { url: string }) {
  return <div className="hs-copy-row">
    <code aria-label="Incoming webhook URL" className="select-all">{url}</code>
    <CopyIcon label="Copy URL" value={url}/>
  </div>;
}
