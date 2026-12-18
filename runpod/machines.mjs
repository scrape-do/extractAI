// Live "Machines" page: this PC + every live RunPod pod of the bake-off, what each GPU is doing right now.
//   node runpod/machines.mjs        -> http://127.0.0.1:4318   (refreshes every 20 s; read-only)
// Pod status comes over ssh (a small python probe sent on stdin, nothing installed on the pods).
import { createServer } from 'node:http';
import { readFileSync, existsSync } from 'node:fs';
import { execFile } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { homedir, tmpdir } from 'node:os';

const HERE = dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT || 4318);
const KEYFILE = (process.env.RUNPOD_SSH_KEY || join(homedir(), '.ssh', 'runpod_ed25519')).replace(/^~(?=[\\/])/, homedir());   // as pod.mjs
// Git's ssh (the key was made by its ssh-keygen); Windows' built-in OpenSSH rejects it when this runs outside Git Bash
const SSH = process.env.SSH_BIN || 'ssh';   // on Windows, SSH_BIN may name Git's ssh.exe
// BUDGET_USD: the account balance the page counts "spent" from; not set, the page shows the balance alone
const BUDGET = process.env.BUDGET_USD ? Number(process.env.BUDGET_USD) : null;
const envVal = (file, key) => (existsSync(file) ? readFileSync(file, 'utf8').match(new RegExp(`^${key}=(.*)$`, 'm'))?.[1]?.trim().replace(/^["']|["']$/g, '') : undefined);
// keys: the environment first, then this repo's .env (as pod.mjs); never printed
const RUNPOD_KEY = process.env.RUNPOD_API_KEY || envVal(join(HERE, '..', '.env'), 'RUNPOD_API_KEY');
const SDO_TOKEN = process.env.SCRAPE_DO_TOKEN || envVal(join(HERE, '..', '.env'), 'SCRAPE_DO_TOKEN');

async function gql(query) {
  const r = await fetch(`https://api.runpod.io/graphql?api_key=${RUNPOD_KEY}`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query }), signal: AbortSignal.timeout(15000) });
  const j = await r.json();
  if (j.errors) throw new Error(JSON.stringify(j.errors).slice(0, 200));
  return j.data;
}

// What the probe reports from a pod: GPUs + known jobs with progress parsed from their logs.
const PROBE = String.raw`
import json, re, subprocess, glob, os
def sh(c):
    try: return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=15).stdout
    except Exception: return ""
gpus = []
for line in sh("nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader,nounits").strip().splitlines():
    p = [x.strip() for x in line.split(",")]
    if len(p) >= 4:
        gpus.append({"name": p[0], "util": float(p[1]), "mem_used": float(p[2]), "mem_total": float(p[3]),
                     "temp": float(p[4]) if len(p) > 4 and p[4].replace('.','',1).isdigit() else None,
                     "power": float(p[5]) if len(p) > 5 and p[5].replace('.','',1).isdigit() else None})
ps = sh("ps -eo etimes,args")
def newest(pattern):
    fs = glob.glob(pattern)
    return max(fs, key=os.path.getmtime) if fs else None
def tail(path, n=20000):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace").replace("\r", "\n")
    except Exception: return ""
JOBS = [  # marker in the command line, label, log
  ("corpus_tools/crawl_sites", "Real-traffic crawl (CrUX, 34 countries)", "/workspace/crawl2.log"),
  ("corpus_tools/fetch_bulk", "Corpus fetch (Web Data Commons)", "/workspace/fetch.log"),
  ("runpod/train_spans", "Fine-tuning the span finder (GLiNER2)", "/workspace/train_spans.log"),
  ("runpod/finetune_laya", "Fine-tuning Laya", "/workspace/ft_r*.log"),
  ("runpod/lora_llm", "Fine-tuning an LLM (LoRA)", "/workspace/lora_*.log"),
  ("ai/make_train", "Building Laya training data", "/workspace/maketrain_*.log"),
  ("ai/make_spans", "Building span training data", "/workspace/make_spans.log"),
  ("ai/make_sft", "Building LLM training data", "/workspace/make_sft.log"),
  ("bench/run.py", "Benchmark run", "/workspace/bench_*.log"),
  ("vllm serve", "vLLM model server", "/workspace/vllm-*.log"),
  ("runpod/screen_llms", "LLM screening", "/workspace/screen.log"),
]
jobs = []
for marker, label, logpat in JOBS:
    lines = [l for l in ps.splitlines() if marker in l and "python3 -" not in l and "grep" not in l]
    if not lines: continue
    secs = max(int(l.split(None, 1)[0]) for l in lines if l.strip().split(None, 1)[0].isdigit())
    log = newest(logpat) if "*" in logpat else logpat
    t = tail(log) if log else ""
    job = {"label": label, "running_s": secs, "log": os.path.basename(log) if log else None}
    m = None
    for m in re.finditer(r"(\d+)/(\d+) sites, (\d+) pages, (\d+) ok, (\d+) credits", t): pass
    if m:
        job.update(done=int(m.group(1)), total=int(m.group(2)), detail=f"{int(m.group(4)):,} pages saved, {int(m.group(5)):,} credits")
    else:
        for m in re.finditer(r"(\d+)/(\d+) done, (\d+) ok, (\d+) credits", t): pass
        if m:
            job.update(done=int(m.group(1)), total=int(m.group(2)), detail=f"{int(m.group(3)):,} ok, {int(m.group(4)):,} credits")
        else:
            for m in re.finditer(r"(\d+)/(\d+) \[([\d:]+)<([\d:?]+)", t): pass
            if m:
                job.update(done=int(m.group(1)), total=int(m.group(2)), detail=f"step {int(m.group(1)):,} of {int(m.group(2)):,}", eta=m.group(4))
            else:
                for m in re.finditer(r"epoch (\d+)/(\d+) step (\d+)", t): pass
                if m:
                    job.update(detail=f"epoch {m.group(1)} of {m.group(2)}, step {int(m.group(3)):,}")
    jobs.append(job)
print(json.dumps({"gpus": gpus, "jobs": jobs}))
`;

function sshProbe(host, port) {
  return new Promise((resolve) => {
    const child = execFile(SSH, ['-i', KEYFILE, '-p', String(port), '-o', 'StrictHostKeyChecking=no', '-o', 'ConnectTimeout=10',
      '-o', 'UserKnownHostsFile=' + join(tmpdir(), 'runpod_known_hosts'), `root@${host}`, 'python3 -'],
    { timeout: 40000, maxBuffer: 1 << 20 }, (err, stdout, stderr) => {
      try { resolve(JSON.parse(stdout.trim().split('\n').pop())); } catch {
        resolve({ error: (String(stderr || '').trim().split('\n').pop() || (err ? String(err.message) : 'no data')).slice(0, 160) });
      }
    });
    child.stdin.end(PROBE);
  });
}

function localGpu() {
  return new Promise((resolve) => execFile('nvidia-smi', ['--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu', '--format=csv,noheader,nounits'],
    { timeout: 10000 }, (err, out) => {
      if (err) return resolve([]);
      resolve(out.trim().split('\n').map((l) => { const p = l.split(',').map((x) => x.trim()); return { name: p[0], util: +p[1], mem_used: +p[2], mem_total: +p[3], temp: +p[4] }; }));
    }));
}

// Compute processes on the local GPU (names only; read-only, nothing is ever stopped from here)
function localGpuApps() {
  return new Promise((resolve) => execFile('nvidia-smi', ['pmon', '-c', '1', '-s', 'u'], { timeout: 10000 }, (err, out) => {
    if (err) return resolve([]);
    const names = new Map();
    for (const line of out.split('\n')) {
      const p = line.trim().split(/\s+/);
      if (p.length < 4 || line.trim().startsWith('#') || p[2] !== 'C') continue;  // "C" = compute only (not desktop apps)
      const name = p[p.length - 1].replace(/\.exe$/i, '');
      const sm = Number(p[3]);
      names.set(name, Math.max(names.get(name) || 0, Number.isFinite(sm) ? sm : 0));
    }
    resolve([...names].sort((a, b) => b[1] - a[1]).map(([n, sm]) => (sm ? `${n} (${sm}%)` : n)));
  }));
}

async function sdoCredits() {
  if (!SDO_TOKEN) return null;
  try {
    const j = await (await fetch(`https://api.scrape.do/info?token=${SDO_TOKEN}`, { signal: AbortSignal.timeout(10000) })).json();
    return { remaining: j.RemainingMonthlyRequest ?? j.remainingMonthlyRequest ?? null, limit: j.MaxMonthlyRequest ?? j.maxMonthlyRequest ?? null };
  } catch { return null; }
}

let snapshot = { machines: [], updated: null };
async function refresh() {
  try {
    const d = await gql(`query{ myself{ clientBalance currentSpendPerHr pods{ id name desiredStatus costPerHr machine{ gpuDisplayName } runtime{ uptimeInSeconds ports{ ip isIpPublic privatePort publicPort } } } } }`);
    const live = d.myself.pods.filter((p) => p.desiredStatus === 'RUNNING');
    const pods = await Promise.all(live.map(async (p) => {
      const ssh = p.runtime?.ports?.find((x) => x.privatePort === 22 && x.isIpPublic);
      const probe = ssh ? await sshProbe(ssh.ip, ssh.publicPort) : { error: 'starting (no ssh yet)' };
      return { kind: 'pod', name: p.name, gpuName: p.machine?.gpuDisplayName, costPerHr: p.costPerHr, uptime: p.runtime?.uptimeInSeconds || 0, ...probe };
    }));
    const others = await localGpuApps();
    const pc = { kind: 'pc', name: 'This PC', gpus: await localGpu(), jobs: [
      { label: 'This project: no GPU work here (kept free on request); only the monitors and the budget watchdog' },
      ...(others.length ? [{ label: 'Your other work on this GPU (not touched)', detail: others.join(', ') }] : []),
    ] };
    snapshot = { machines: [pc, ...pods], balance: d.myself.clientBalance, spendPerHr: d.myself.currentSpendPerHr, budget: BUDGET,
      credits: await sdoCredits(), updated: new Date().toISOString() };
  } catch (e) {
    snapshot = { ...snapshot, error: e.message, updated: new Date().toISOString() };
  }
}
refresh();
setInterval(refresh, 20000);

const PAGE = String.raw`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Machines</title><style>
:root{--bg:#f4f3ef;--card:#fff;--ink:#1c1c1a;--muted:#6b6a64;--line:#e4e2db;--bar:#e9e7e0;--gpu:#2f6fe4;--mem:#8a5cf6;--job:#1f9d6b;--warn:#c27a00}
@media (prefers-color-scheme:dark){:root{--bg:#121315;--card:#1b1c1f;--ink:#ecebe6;--muted:#9b9a92;--line:#2b2c30;--bar:#26272b;--gpu:#6f9bff;--mem:#b394ff;--job:#3fcf96;--warn:#f0b04a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header{display:flex;flex-wrap:wrap;gap:12px 28px;align-items:baseline;padding:18px 24px;border-bottom:1px solid var(--line)}
h1{font-size:19px;margin:0}.k{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.05em}.v{font-size:17px;font-weight:600}
.stat{display:flex;flex-direction:column}.upd{margin-left:auto;color:var(--muted);font-size:12px}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px;padding:20px 24px;max-width:1500px}
.m{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.top{display:flex;align-items:center;gap:10px}.dot{width:10px;height:10px;border-radius:50%;background:var(--job);box-shadow:0 0 0 0 var(--job);animation:p 2s infinite}
.dot.idle{background:var(--muted);animation:none}@keyframes p{0%{box-shadow:0 0 0 0 rgba(31,157,107,.5)}70%{box-shadow:0 0 0 8px rgba(31,157,107,0)}100%{box-shadow:0 0 0 0 rgba(31,157,107,0)}}
.name{font-weight:700;font-size:16px}.sub{color:var(--muted);font-size:12.5px;margin-top:2px}
.row{margin-top:12px}.lab{display:flex;justify-content:space-between;font-size:12.5px;color:var(--muted);margin-bottom:4px}
.bar{height:9px;background:var(--bar);border-radius:6px;overflow:hidden}.fill{height:100%;border-radius:6px;transition:width .6s}
.jobs{margin-top:14px;border-top:1px solid var(--line);padding-top:10px}.job{margin-top:10px}.jt{font-weight:600}.jd{color:var(--muted);font-size:12.5px}
.err{color:var(--warn);font-size:12.5px;margin-top:8px}
</style></head><body><header><h1>Machines</h1><div id="stats" style="display:contents"></div><div class="upd" id="upd"></div></header><main id="grid"></main>
<script>
const $=(i)=>document.getElementById(i);const esc=(s)=>String(s??'').replace(/[&<>"]/g,(c)=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const hm=(s)=>{s=Math.round(s||0);const h=Math.floor(s/3600),m=Math.floor(s%3600/60);return h?h+' h '+m+' min':m+' min'};
const bar=(label,pct,right,color)=>'<div class="row"><div class="lab"><span>'+label+'</span><span>'+right+'</span></div><div class="bar"><div class="fill" style="width:'+Math.max(0,Math.min(100,pct))+'%;background:'+color+'"></div></div></div>';
async function load(){
  let d; try{d=await (await fetch('/api/machines')).json()}catch(e){$('upd').textContent='cannot reach the status server';return}
  const spent=d.budget!=null?d.budget-(d.balance??d.budget):null;
  $('stats').innerHTML=(spent!=null?'<div class="stat"><span class="k">RunPod spent</span><span class="v">$'+spent.toFixed(2)+' of $'+d.budget+'</span></div>'
   :'<div class="stat"><span class="k">RunPod balance</span><span class="v">$'+Number(d.balance??0).toFixed(2)+'</span></div>')
   +'<div class="stat"><span class="k">Spending now</span><span class="v">$'+(d.spendPerHr??0).toFixed(2)+' / h</span></div>'
   +(d.credits&&d.credits.remaining!=null?'<div class="stat"><span class="k">Scrape.do credits left</span><span class="v">'+Number(d.credits.remaining).toLocaleString()+'</span></div>':'');
  $('upd').textContent=d.updated?'updated '+new Date(d.updated).toLocaleTimeString()+' · refreshes every 20 s':'loading…';
  $('grid').innerHTML=(d.machines||[]).map((m)=>{
    const g=(m.gpus||[])[0];const busy=(m.jobs||[]).some((j)=>j.total||j.detail)||(g&&g.util>5);
    let h='<div class="m"><div class="top"><span class="dot '+(busy?'':'idle')+'"></span><div><div class="name">'+esc(m.kind==='pod'?'RunPod · '+m.name:m.name)+'</div>'
      +'<div class="sub">'+esc(g?g.name:(m.gpuName||''))+(m.costPerHr?' · $'+m.costPerHr+'/h':'')+(m.uptime?' · up '+hm(m.uptime):'')+'</div></div></div>';
    if(g){h+=bar('GPU load',g.util,g.util+'%'+(g.temp?' · '+g.temp+'°C':''),'var(--gpu)')+bar('GPU memory',100*g.mem_used/g.mem_total,(g.mem_used/1024).toFixed(1)+' / '+(g.mem_total/1024).toFixed(0)+' GB','var(--mem)')}
    if(m.error)h+='<div class="err">'+esc(m.error)+'</div>';
    h+='<div class="jobs"><div class="k">Working on</div>'+((m.jobs||[]).length?m.jobs.map((j)=>{
      const pct=j.total?100*j.done/j.total:null;
      return '<div class="job"><div class="jt">'+esc(j.label)+'</div>'+(j.detail||j.running_s?'<div class="jd">'+esc(j.detail||'')+(j.running_s?(j.detail?' · ':'')+'running '+hm(j.running_s):'')+(j.eta&&j.eta!=='?'?' · about '+esc(j.eta)+' left':'')+'</div>':'')
        +(pct!=null?bar('',pct,pct.toFixed(0)+'%','var(--job)'):'')+'</div>'}).join(''):'<div class="jd" style="margin-top:8px">idle</div>')+'</div></div>';
    return h}).join('');
}
load();setInterval(load,20000);
</script></body></html>`;

createServer(async (req, res) => {
  if (req.url.startsWith('/api/machines')) {
    res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
    return res.end(JSON.stringify(snapshot));
  }
  res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
  res.end(PAGE);
}).listen(PORT, '127.0.0.1', () => console.log(`machines page on http://127.0.0.1:${PORT}`));
