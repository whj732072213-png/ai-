import type { Draft, Material } from "@/api/preparation";

// 只有浏览器、页面基址和平台接口都在本机时才自动提交原文。其他部署保留手动生成。
export function localPreview(page:string,api:string,base=page){
  const loopback=(url:URL)=>["http:","https:"].includes(url.protocol)
    && ["127.0.0.1","localhost","[::1]"].includes(url.hostname);
  try{
    return loopback(new URL(page)) && loopback(new URL(base)) && loopback(new URL(api,base));
  }catch{return false;}
}

export type DraftState =
  | {status:"idle"|"loading"|"error"; draft?:undefined}
  | {status:"ready"; draft:Draft};

// 仅保留当前输入。手动生成可以接手正在执行的同一请求，不会再提交一次。
export function previewQueue(
  load:(material:Material,signal:AbortSignal)=>Promise<Draft>,
  update:(state:DraftState)=>void,
  delay=650
) {
  let timer:ReturnType<typeof setTimeout>|undefined;
  let current:{key:string;abort:AbortController;result:Promise<Draft>}|undefined;
  const key=(m:Material)=>JSON.stringify([m.project_id,m.mode,m.source_id,m.text]);
  function clear(){
    clearTimeout(timer);
    current?.abort.abort();
    current=undefined;
    update({status:"idle"});
  }
  function schedule(material:Material){
    clear();
    if(material.mode!=="new" || material.source_id || !material.text.trim())return;
    timer=setTimeout(()=>{
      const abort=new AbortController();
      const job={key:key(material),abort,result:load(material,abort.signal)};
      current=job;
      update({status:"loading"});
      job.result.then(draft=>{
        if(current===job)update({status:"ready",draft});
      },()=>{
        if(current===job){
          current=undefined;
          update({status:"error"});
        }
      });
    },delay);
  }
  function take(material:Material){
    const match=current?.key===key(material)?current:undefined;
    if(match)current=undefined;
    clear();
    return match?.result;
  }
  return {schedule,take,clear};
}
