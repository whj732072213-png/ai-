// Only ever run against the temporary FastAPI server in verify-change-review.py.
import assert from "node:assert/strict";
import {mkdir} from "node:fs/promises";
import {chromium} from "playwright";

export async function openReview(){
  const port=Number(process.argv[2]);
  assert(Number.isInteger(port) && port>1024 && port!==8000);
  const origin="http://127.0.0.1:"+port;
  const out=process.env.ATP_SCREENSHOTS;
  if(out)await mkdir(out,{recursive:true});
  const browser=await chromium.launch({headless:true});
  const page=await browser.newPage({permissions:["clipboard-read","clipboard-write"],viewport:{width:1440,height:990}});
  page.setDefaultTimeout(5500);
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
  const panel=page.locator(".prep-drawer:visible");
  const click=name=>panel.getByRole("button",{name,exact:true}).click();
  const input=name=>panel.getByLabel(name,{exact:true});
  async function proof(name,anchor,drawer=panel) {
    for(const width of [1440,390,320]){
      await page.setViewportSize({width,height:width===1440?990:844});
      await page.waitForTimeout(250);
      const body=drawer.locator(".el-drawer__body").first();
      if(anchor)await anchor.evaluate(el=>el.scrollIntoView({block:"start"}));
      else await body.evaluate(e=>e.scrollTop=0);
      await page.waitForTimeout(150);
      if(out)await drawer.screenshot({path:out+"/"+name+"-"+width+".png"});
      for(const e of [page.locator("body"),drawer,body]){
        assert(await e.evaluate(el=>el.scrollWidth-el.clientWidth<=1),name+" overflow "+width);
      }
      const clipped=await drawer.locator("textarea:visible").evaluateAll(fields=>fields.filter(el=>el.scrollHeight-el.clientHeight>2).map(el=>el.getAttribute("aria-label")));
      assert.deepEqual(clipped,[],name+" clipped "+width);
    }
    await page.setViewportSize({width:1440,height:990});
  }
  async function close(error) {
    try{
      if(error && out)await page.screenshot({path:out+"/debug.png"});
      if(error)throw error;
      assert.deepEqual(errors,[]);
    }finally{await browser.close();}
  }
  return {origin,page,panel,click,input,proof,close};
}
