// Static-only loopback fixture server. There is deliberately no backend/API proxy.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import {createHash} from 'node:crypto';

export function frontendBuildFingerprint(root) {
  const dist = path.join(root,'frontend/dist');
  const files = ['index.html',...fs.readdirSync(path.join(dist,'assets')).filter(name => /^(index|E2ERunsView|E2EScenariosView|ExecutionsView)-.*\.js$/.test(name)).map(name => `assets/${name}`)];
  return Object.fromEntries(files.map(file => [file,createHash('sha256').update(fs.readFileSync(path.join(dist,file))).digest('hex')]));
}

export async function serveFrontendBuild(root) {
  const dist = path.join(root, 'frontend/dist');
  const mime = {'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml'};
  const server = http.createServer((request,response) => {
    const pathname = decodeURIComponent(new URL(request.url,'http://localhost').pathname);
    if (pathname.startsWith('/api/')) {
      response.writeHead(500,{'Content-Type':'application/json'});
      response.end(JSON.stringify({detail:'Unexpected unmocked API call in static browser fixture'}));
      return;
    }
    let file = path.resolve(dist, `.${pathname}`);
    if (!file.startsWith(`${dist}/`) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(dist,'index.html');
    response.setHeader('Content-Type',mime[path.extname(file)] || 'application/octet-stream');
    response.end(fs.readFileSync(file));
  });
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
  return {base:`http://127.0.0.1:${server.address().port}`,build:frontendBuildFingerprint(root),close:() => new Promise(resolve => server.close(resolve))};
}

export function evidenceLabel() {
  const value = process.env.PHASE3_EVIDENCE_LABEL || '';
  if (value && !/^[a-zA-Z0-9_-]{1,64}$/.test(value)) throw new Error('PHASE3_EVIDENCE_LABEL must be a safe filename suffix');
  return value ? `-${value}` : '';
}

export async function settleFrontendMotion(page) {
  await page.evaluate(() => Promise.allSettled(document.getAnimations().filter(animation => Number.isFinite(animation.effect?.getComputedTiming().endTime)).map(animation => animation.finished)));
}
