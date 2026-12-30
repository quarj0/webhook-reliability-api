/** Bounded UTF-8 JSON read for authenticated dashboard receipts.
 * Reject malformed declared size and cap streamed bytes independently.
 */
export async function boundedDashboardJSON(response:Response,maxBytes:number):Promise<unknown>{
  const declared=response.headers.get("content-length");
  if((declared!==null&&(!/^\d+$/.test(declared)||Number(declared)>maxBytes))||!response.body){
    await response.body?.cancel().catch(()=>undefined);
    return null;
  }
  const reader=response.body.getReader();
  const decoder=new TextDecoder("utf-8",{fatal:true});
  let total=0,raw="";
  try{
    while(true){
      const {done,value}=await reader.read();
      if(done)break;
      total+=value.byteLength;
      if(total>maxBytes){await reader.cancel().catch(()=>undefined);return null;}
      raw+=decoder.decode(value,{stream:true});
    }
    raw+=decoder.decode();
    return JSON.parse(raw) as unknown;
  }catch{
    await reader.cancel().catch(()=>undefined);
    return null;
  }finally{reader.releaseLock();}
}
