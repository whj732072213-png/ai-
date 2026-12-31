// Read-only post-deployment checks. Never click or submit, never navigate off this instance.
import {createRequire} from "node:module";
import {readFileSync,writeFileSync} from "node:fs";
import path from "node:path";
import {fileURLToPath} from "node:url";
const base="http://127.0.0.1:8000";
const here=path.dirname(fileURLToPath(import.meta.url));
const {chromium}=createRequire(path.resolve("e2e-runner/package.json"))("playwright");
const pages=JSON.parse(readFileSync(path.join(here,"workstation-pages.json"),"utf8"));
if(pages.length!==17)throw Error("Incomplete checklist");
const result={pages:[],errors:[],expected:[],blocked:[]};
const browser=await chromium.launch({headless:true});
try {
 const ctx=await browser.newContext({viewport:{width:1440,height:900},serviceWorkers:"block"});
 await ctx.route("**/*",route=>{
   const r=route.request(), url=new URL(r.url());
   if(url.origin===base && ["GET","HEAD"].includes(r.method()))return route.continue();
   result.blocked.push([r.method(),url.origin===base?url.pathname:"external"]);
   return route.abort();
 });
 const page=await ctx.newPage();
 page.on("pageerror",()=>result.errors.push(["script",new URL(page.url()).pathname]));
 const pending=[];
 const empty=new Map([
   ["/api/e2e/source/config",["该项目未配置源码自动发现","当前项目未配置源码自动发现"]],
   ["/api/e2e/source/candidates",["该项目没有源码扫描记录（请先执行扫描）","还没有扫描结果"]]
 ]);
 page.on("response",r=>{
   const url=new URL(r.url());
   if(r.status()>=400){
     const pair=empty.get(url.pathname);
     if(r.status()===404 && pair && new URL(page.url()).pathname==="/e2e/source"){
       pending.push(r.json().then(async body=>{
         if(body.detail!==pair[0])throw Error("unexpected 404");
         await page.getByText(pair[1],{exact:false}).first().waitFor({state:"visible",timeout:5000});
         result.expected.push([404,url.pathname,body.detail,pair[1]]);
       }).catch(()=>result.errors.push([404,url.pathname])));
     }else result.errors.push([r.status(),url.pathname]);
   }
 });
 for (const [url,marker] of pages){
   try{
     const resp=await page.goto(base+url,{waitUntil:"domcontentloaded",timeout:20000});
     if(!resp||resp.status()!==200||new URL(page.url()).pathname!==url) throw Error("Route lost");
     await page.getByRole(marker.role,{name:marker.name,exact:true}).first().waitFor({state:"visible",timeout:12000});
     await page.waitForLoadState("networkidle",{timeout:10000});
     await Promise.all(pending.splice(0));
     result.pages.push({url,visible:marker.name});
     console.log("OK",url,marker.name);
   }catch(e){ result.errors.push(["route",url,e.name]);console.log("FAIL",url,e.name); }
 }
} finally {
 await browser.close();
 writeFileSync(process.argv[2],JSON.stringify(result,null,2));
}
if(result.errors.length||result.blocked.length||result.pages.length!==17)process.exitCode=1;
