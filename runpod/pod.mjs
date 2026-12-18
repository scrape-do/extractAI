// RunPod control for the scrape-ai bake-off, with a hard budget cap.
//
//   node runpod/pod.mjs balance                      account balance, spend/h, this experiment's ledger
//   node runpod/pod.mjs gpus                         live community prices + stock for the GPUs we use
//   node runpod/pod.mjs up <name> --gpu 4090 --hours 4 [--spot] [--disk 100]
//        [--cloud secure] [--cuda 13.0] [--dc EU-RO-1] [--ports "22/tcp,8080/http"] [--vcpu 4] [--mem 20]
//   node runpod/pod.mjs up <name> --cpu cpu3g-2-8 --hours 24 [--disk 20] [--ports ...]   a CPU pod (secure), same ledger
//        [--volume <network volume id> --dc <its data center> [--mount /runpod-volume]]   with a network volume
//   node runpod/pod.mjs ssh <name>                   print the ssh command
//   node runpod/pod.mjs push <name> <local-dir> [remote-dir]     tar + scp a folder to the pod
//   node runpod/pod.mjs run <name> "<command>"       run a command on the pod (ssh)
//   node runpod/pod.mjs stop <name> <pattern>        kill matching processes + their workers (safe: pattern never in a cmdline)
//   node runpod/pod.mjs pull <name> <remote-path> <local-dir>
//   node runpod/pod.mjs down <name>|--all            terminate (and settle the ledger)
//   node runpod/pod.mjs watchdog                     every 5 min: kill pods past their hours; kill all near the cap
//
// Key: RUNPOD_API_KEY (never printed), from the environment, else from this repo's .env. `balance` names the source in
// use. Budget: the ledger's cap, tracked in runpod/ledger.json = sum of (price/h x hours) of every pod launched, planned
// hours counted up front. BUDGET_USD (no default) sets the cap when a ledger is first written; `up` refuses without one.
// RUNPOD_ACCOUNT=<label>: a second RunPod account with its own ledger and cap (runpod/ledger-<label>.json); its key must
// come from RUNPOD_API_KEY in the environment (this repo's .env is not read then).
// ssh: RUNPOD_SSH_KEY (default ~/.ssh/runpod_ed25519; make it with ssh-keygen -t ed25519 -f <path>); `up` puts its .pub
// on the pod.
import { readFileSync, writeFileSync, existsSync, mkdirSync, statSync, unlinkSync } from 'node:fs';
import { execFileSync, spawnSync } from 'node:child_process';
import { join, dirname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import { homedir, tmpdir } from 'node:os';

const HERE = dirname(fileURLToPath(import.meta.url));
const ACCOUNT = (process.env.RUNPOD_ACCOUNT || '').replace(/[^A-Za-z0-9_-]/g, '');   // a ledger label (header)
const ENVS = ACCOUNT ? [] : [join(HERE, '..', '.env')];   // a labelled command never rents on the account of this .env
const LEDGER = join(HERE, ACCOUNT ? `ledger-${ACCOUNT}.json` : 'ledger.json');
const BUDGET = process.env.BUDGET_USD ? Number(process.env.BUDGET_USD) : null;   // the cap of a new ledger; no default
const KEYFILE = (process.env.RUNPOD_SSH_KEY || join(homedir(), '.ssh', 'runpod_ed25519')).replace(/^~(?=[\\/])/, homedir());
const IMAGE = process.env.POD_IMAGE || 'runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04';
const GPU = { 4090: 'NVIDIA GeForce RTX 4090', 5090: 'NVIDIA GeForce RTX 5090', 3090: 'NVIDIA GeForce RTX 3090', l4: 'NVIDIA L4', a40: 'NVIDIA A40',
  l40s: 'NVIDIA L40S', a6000: 'NVIDIA RTX A6000', a100: 'NVIDIA A100 80GB PCIe', h100: 'NVIDIA H100 PCIe', 'h100sxm': 'NVIDIA H100 80GB HBM3' };

function apiKey() {
  const k = process.env.RUNPOD_API_KEY || ENVS.map(envKey).find(Boolean);
  if (!k) throw new Error(ACCOUNT ? `RUNPOD_API_KEY not set: with RUNPOD_ACCOUNT=${ACCOUNT}, set that account's key in the environment`
    : `RUNPOD_API_KEY not found (the environment, or ${ENVS.join(' or ')})`);
  return k;
}
function envKey(file) {
  return existsSync(file) ? readFileSync(file, 'utf8').match(/^RUNPOD_API_KEY=(.*)$/m)?.[1]?.trim().replace(/^["']|["']$/g, '') || '' : '';
}
function keySource() {   // which account a command talks to: the file's path, never its value
  return process.env.RUNPOD_API_KEY ? 'the RUNPOD_API_KEY environment variable' : ENVS.find(envKey) || 'none';
}
async function gql(query, variables = {}) {
  const r = await fetch(`https://api.runpod.io/graphql?api_key=${apiKey()}`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query, variables }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.errors) throw new Error(`RunPod API ${r.status}: ${JSON.stringify(j.errors || j).slice(0, 400)}`);
  return j.data;
}

const NEVER_PUSH = ['.env', '.env.*', '.git', 'ledger*.json', '*.pem', '*.key', 'id_rsa*', 'id_ed25519*'];   // `push` leaves these out at any depth
const ledger = () => (existsSync(LEDGER) ? JSON.parse(readFileSync(LEDGER, 'utf8')) : { budget: BUDGET, pods: [] });
const saveLedger = (l) => writeFileSync(LEDGER, JSON.stringify(l, null, 1));
// `up` and `down` read the ledger, call RunPod, then write it back. Two of them at once (several launchers in parallel)
// would drop each other's pods from the ledger, and a pod the ledger does not know is never deleted. One at a time.
const LOCK = LEDGER + '.lock';
async function withLedgerLock(fn) {
  const t0 = Date.now();
  for (;;) {
    try { writeFileSync(LOCK, String(process.pid), { flag: 'wx' }); break; } catch (e) {
      if (e.code !== 'EEXIST') throw e;
      let age = 0;
      try { age = Date.now() - statSync(LOCK).mtimeMs; } catch { continue; }
      if (age > 120000) { try { unlinkSync(LOCK); } catch {} continue; }   // left behind by a command that crashed
      if (Date.now() - t0 > 240000) throw new Error('the ledger is locked by another pod command');
      await new Promise((r) => setTimeout(r, 300));
    }
  }
  try { return await fn(); } finally { try { unlinkSync(LOCK); } catch {} }
}
const hoursSince = (iso) => (Date.now() - Date.parse(iso)) / 3.6e6;
// committed = finished pods at their real cost + live pods at their full planned cost (worst case)
const committed = (l) => l.pods.reduce((a, p) => a + (p.endedAt ? p.pricePerHr * p.hoursRun : p.pricePerHr * Math.max(p.plannedHours, hoursSince(p.startedAt))), 0);

const args = process.argv.slice(2);
const flag = (k, d) => { const i = args.indexOf(k); return i > -1 ? args[i + 1] : d; };
const has = (k) => args.includes(k);

async function podInfo(id) {
  const d = await gql(`query($id:String!){ pod(input:{podId:$id}){ id name desiredStatus costPerHr runtime{ uptimeInSeconds ports{ ip isIpPublic privatePort publicPort type } } } }`, { id });
  return d.pod;
}
function findPod(name) {
  const p = ledger().pods.find((x) => x.name === name && !x.endedAt);
  if (!p) throw new Error(`no live pod named ${name} in the ledger`);
  return p;
}
async function sshTarget(name) {
  const p = findPod(name);
  const info = await podInfo(p.id);
  const port = info?.runtime?.ports?.find((x) => x.privatePort === 22 && x.isIpPublic);
  if (!port) throw new Error(`pod ${name} has no public SSH port yet (status ${info?.desiredStatus}, uptime ${info?.runtime?.uptimeInSeconds ?? 0}s)`);
  return { host: port.ip, port: String(port.publicPort) };
}
const sshArgs = (t) => ['-i', KEYFILE, '-p', t.port, '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=' + join(tmpdir(), 'runpod_known_hosts'), '-o', 'ServerAliveInterval=30', `root@${t.host}`];

async function terminate(p, l) {
  try { await gql(`mutation($id:String!){ podTerminate(input:{podId:$id}) }`, { id: p.id }); } catch (e) { console.log(`terminate ${p.name}: ${e.message}`); }
  p.endedAt = new Date().toISOString();
  p.hoursRun = +hoursSince(p.startedAt).toFixed(3);
  saveLedger(l);
  console.log(`terminated ${p.name} (${p.gpu}) after ${p.hoursRun} h = $${(p.hoursRun * p.pricePerHr).toFixed(2)}`);
}

const cmd = args[0];
if (cmd === 'balance') {
  const d = await gql(`query{ myself{ clientBalance currentSpendPerHr spendLimit } }`);
  const l = ledger();
  console.log(`account key from ${keySource()}`);
  console.log(`account balance $${d.myself.clientBalance?.toFixed?.(2)} · spending now $${d.myself.currentSpendPerHr}/h · account spend limit $${d.myself.spendLimit}/h`);
  console.log(l.budget == null ? `experiment budget not set (BUDGET_USD) · committed $${committed(l).toFixed(2)}`
    : `experiment budget $${l.budget} · committed $${committed(l).toFixed(2)} · left $${(l.budget - committed(l)).toFixed(2)}`);
  for (const p of l.pods) console.log(`  ${p.endedAt ? 'done' : 'LIVE'} ${p.name.padEnd(14)} ${p.gpu.padEnd(26)} $${p.pricePerHr}/h  ${p.endedAt ? `${p.hoursRun} h` : `${hoursSince(p.startedAt).toFixed(2)} of ${p.plannedHours} h`}`);
} else if (cmd === 'gpus') {
  const d = await gql(`query{ gpuTypes{ id displayName memoryInGb communityPrice securePrice communitySpotPrice lowestPrice(input:{gpuCount:1}){ minimumBidPrice uninterruptablePrice stockStatus } } }`);
  const want = new Set(Object.values(GPU));
  for (const g of d.gpuTypes.filter((x) => want.has(x.id)).sort((a, b) => (a.communityPrice || 99) - (b.communityPrice || 99))) {
    console.log(`${g.id.padEnd(28)} ${String(g.memoryInGb).padStart(3)} GB  community $${g.communityPrice ?? '-'}/h  spot $${g.communitySpotPrice ?? g.lowestPrice?.minimumBidPrice ?? '-'}/h  secure $${g.securePrice ?? '-'}/h  stock ${g.lowestPrice?.stockStatus ?? '?'}`);
  }
} else if (cmd === 'up') {
  const name = args[1];
  // --cpu <instance id> (e.g. cpu3g-2-8 = 2 vCPU, 8 GB): a CPU pod, no GPU; secure cloud, priced by cpuFlavors
  const cpuInst = flag('--cpu');
  const gpuId = cpuInst ? `CPU ${cpuInst}` : GPU[(flag('--gpu', '4090') + '').toLowerCase()] || flag('--gpu');
  const hours = Number(flag('--hours', 2));
  const spot = has('--spot');
  const disk = Number(flag('--disk', 100));
  if (!name || !gpuId || !(hours > 0)) throw new Error('usage: up <name> --gpu 4090 --hours 4 [--spot] [--disk 100]');
  if (cpuInst && spot) throw new Error('--cpu pods are on-demand only (no --spot)');
  await withLedgerLock(async () => {
  const l = ledger();
  if (l.pods.some((p) => p.name === name && !p.endedAt)) throw new Error(`pod ${name} already live`);
  const price = cpuInst ? null : (await gql(`query{ gpuTypes{ id communityPrice securePrice communitySpotPrice lowestPrice(input:{gpuCount:1}){ minimumBidPrice uninterruptablePrice } } }`)).gpuTypes.find((g) => g.id === gpuId);
  const secure = (flag('--cloud', 'community') + '').toLowerCase() === 'secure';
  const cpuPrice = async () => (await gql(`query($i:String!){ cpuFlavors{ id specifics(input:{instanceId:$i}){ stockStatus securePrice } } }`, { i: cpuInst }))
    .cpuFlavors.find((f) => f.id === cpuInst.split('-')[0])?.specifics?.securePrice;
  const perHr = cpuInst ? await cpuPrice() : spot ? (price?.communitySpotPrice || price?.lowestPrice?.minimumBidPrice) : secure ? price?.securePrice : (price?.communityPrice || price?.lowestPrice?.uninterruptablePrice);
  if (!perHr) throw new Error(`no community price for ${gpuId} right now`);
  const cost = perHr * hours;
  if (l.budget == null || !Number.isFinite(l.budget)) throw new Error(`REFUSED: ${LEDGER} has no budget: set BUDGET_USD (the cap in USD) for its first pod`);
  const left = l.budget - committed(l);
  if (cost > left) throw new Error(`REFUSED: ${hours} h of ${gpuId} = $${cost.toFixed(2)} but only $${left.toFixed(2)} of the $${l.budget} budget is left`);
  const pub = readFileSync(KEYFILE + '.pub', 'utf8').trim();
  // self-destruct after the planned hours, even if this PC is off
  const killAt = Math.ceil(hours * 3600);
  const dockerArgs = `bash -c "(sleep ${killAt}; runpodctl remove pod \\$RUNPOD_POD_ID) & /start.sh"`;
  const input = `{ cloudType: ${(flag("--cloud", "community") + "").toUpperCase()}, gpuCount: 1, gpuTypeId: "${gpuId}", name: "${name}", imageName: "${IMAGE}",
    containerDiskInGb: ${disk}, volumeInGb: 0,${flag("--cuda") ? ` allowedCudaVersions: [${flag("--cuda").split(",").map((v) => `"${v}"`).join(",")}],` : ""}${flag("--dc") ? ` dataCenterId: ${JSON.stringify(flag("--dc"))},` : ""} minVcpuCount: ${Number(flag("--vcpu", 4))}, minMemoryInGb: ${Number(flag("--mem", 20))}, ports: ${JSON.stringify(flag("--ports", "22/tcp,8000/http"))},
    dockerArgs: ${JSON.stringify(dockerArgs)}, env: [{ key: "PUBLIC_KEY", value: ${JSON.stringify(pub)} }, { key: "HF_XET_HIGH_PERFORMANCE", value: "1" }]
    ${spot ? `, bidPerGpu: ${perHr}` : ''} }`;
  // --volume <network volume id> [--mount /runpod-volume]: attach a network volume (its data center: pass --dc too)
  const vol = flag('--volume') ? ` networkVolumeId: ${JSON.stringify(flag('--volume'))}, volumeMountPath: ${JSON.stringify(flag('--mount', '/runpod-volume'))},` : '';
  const cpuInput = `{ cloudType: SECURE, instanceId: "${cpuInst}", name: "${name}", imageName: "${IMAGE}", containerDiskInGb: ${disk},${flag("--dc") ? ` dataCenterId: ${JSON.stringify(flag("--dc"))},` : ""}${vol}
    ports: ${JSON.stringify(flag("--ports", "22/tcp,8000/http"))}, startSsh: true, dockerArgs: ${JSON.stringify(dockerArgs)},
    env: [{ key: "PUBLIC_KEY", value: ${JSON.stringify(pub)} }] }`;
  if (vol && !cpuInst) throw new Error('--volume is only wired for --cpu pods so far');
  const back = 'id costPerHr machineId machine{ gpuDisplayName podHostId location }';
  const m = cpuInst ? `mutation{ deployCpuPod(input:${cpuInput}){ ${back} } }` : spot ? `mutation{ podRentInterruptable(input:${input}){ ${back} } }` : `mutation{ podFindAndDeployOnDemand(input:${input}){ ${back} } }`;
  const d = await gql(m);
  const pod = d.deployCpuPod || d.podRentInterruptable || d.podFindAndDeployOnDemand;
  // machine = the physical host: a host whose GPU does not start is recognised when RunPod hands it out again
  l.pods.push({ name, id: pod.id, machine: pod.machineId || '', location: pod.machine?.location || '', gpu: gpuId, spot, pricePerHr: pod.costPerHr || perHr, plannedHours: hours, startedAt: new Date().toISOString() });
  saveLedger(l);
  console.log(`launched ${name}: ${gpuId}${spot ? ' (spot)' : ''} on machine ${pod.machineId || '?'} (${pod.machine?.location || '?'}) at $${pod.costPerHr || perHr}/h for ${hours} h (max $${cost.toFixed(2)}); self-destructs after ${hours} h. Budget left after it: $${(left - cost).toFixed(2)}`);
  });
} else if (cmd === 'ssh') {
  const t = await sshTarget(args[1]);
  console.log(`ssh ${sshArgs(t).join(' ')}`);
} else if (cmd === 'run') {
  const script = args.slice(2).join(' ');
  // A kill by pattern inside the command line matches the ssh shell carrying it and kills that shell first, so the rest
  // of the command never runs (four times so far). Only `stop`, which sends the pattern over stdin, may kill by pattern.
  if (/\b(pkill|killall)\b|pgrep\b[^|;&]*\|\s*xargs\s+(-\S+\s+)*kill/.test(script)) {
    console.error('REFUSED: kill-by-pattern inside `run` kills its own shell. Use: node runpod/pod.mjs stop <pod> <pattern>');
    process.exit(2);
  }
  const t = await sshTarget(args[1]);
  const r = spawnSync('ssh', [...sshArgs(t), script], { stdio: 'inherit' });
  process.exit(r.status ?? 1);
} else if (cmd === 'stop') {
  // Stop processes by pattern on the pod. The pattern travels over stdin, never in a command line,
  // so it cannot match the ssh shell that runs the kill (the self-kill bug of `pkill -f x; ...; start x`).
  // Kills the whole process group of each match, so pool workers die with their parent.
  const [, name, ...pat] = args;
  if (!name || !pat.length) throw new Error('usage: stop <name> <pattern>');
  const t = await sshTarget(name);
  const script = 'read -r p; me=$$; for pid in $(pgrep -f -- "$p"); do [ "$pid" = "$me" ] && continue; pg=$(ps -o pgid= -p $pid | tr -d " "); kill -- -$pg 2>/dev/null || kill $pid; done; sleep 2; echo "left: $(pgrep -fc -- "$p")"';
  const r = spawnSync('ssh', [...sshArgs(t), script], { input: pat.join(' ') + '\n', encoding: 'utf8' });
  process.stdout.write(r.stdout || '');
  process.exit(r.status ?? 1);
} else if (cmd === 'push') {
  const [, name, local, remote = '/workspace'] = args;
  const t = await sshTarget(name);
  const tar = join(tmpdir(), `${basename(local)}.tgz`);
  // Windows: GNU tar/scp read 'C:' as a host, so tar gets --force-local and scp runs from the temp dir with a bare name
  // Secrets and the spend log never leave this PC: .env files (the RunPod key lives in the repo's .env), keys, .git.
  execFileSync('tar', ['--force-local', ...NEVER_PUSH.map((x) => `--exclude=${x}`), '--exclude=node_modules', '--exclude=.venv', '--exclude=__pycache__', '--exclude=data', '--exclude=bigcorpus', '--exclude=bench/tasks', '--exclude=bench/results_pod', '--exclude=story', '--exclude=corpus/_fails', '-czf', tar, '-C', dirname(local), basename(local)], { stdio: 'inherit' });
  execFileSync('scp', ['-i', KEYFILE, '-P', t.port, '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=' + join(tmpdir(), 'runpod_known_hosts'), basename(tar), `root@${t.host}:${remote}/`], { stdio: 'inherit', cwd: dirname(tar) });
  // The unpack runs over a second ssh connection, and that one can time out on its own (26 Nov 2026: "pushed" was
  // printed after such a timeout, the job then found no setup.sh and a rented machine was thrown away). Check it,
  // retry it, and say so when it fails. The remote line is safe to repeat: it unpacks only while the archive is there.
  const unpack = `cd ${remote} && if [ -f ${basename(tar)} ]; then tar --no-same-owner -xzf ${basename(tar)} && rm ${basename(tar)}; fi && [ -e ${basename(local)} ]`;
  let unpacked = false;
  for (let i = 0; i < 4 && !unpacked; i++) {
    if (i) spawnSync(process.execPath, ['-e', 'setTimeout(() => {}, 20000)']);
    unpacked = spawnSync('ssh', [...sshArgs(t), unpack], { stdio: 'inherit' }).status === 0;
  }
  try { unlinkSync(tar); } catch {}   // the local archive is only a transport copy; left behind it fills the temp folder
  if (!unpacked) { console.error(`push FAILED: ${basename(local)} did not unpack on ${name}`); process.exit(1); }
  console.log(`pushed ${local} -> ${name}:${remote}/${basename(local)}`);
} else if (cmd === 'pull') {
  const [, name, remote, local] = args;
  const t = await sshTarget(name);
  mkdirSync(local, { recursive: true });
  execFileSync('scp', ['-r', '-i', KEYFILE, '-P', t.port, '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=' + join(tmpdir(), 'runpod_known_hosts'), `root@${t.host}:${remote}`, '.'], { stdio: 'inherit', cwd: local });
} else if (cmd === 'down') {
  await withLedgerLock(async () => {
    const l = ledger();
    const targets = has('--all') ? l.pods.filter((p) => !p.endedAt) : l.pods.filter((p) => p.name === args[1] && !p.endedAt);
    if (!targets.length) throw new Error(`no live pod named ${args[1]} in the ledger`);
    for (const p of targets) await terminate(p, l);
  });
} else if (cmd === 'watchdog') {
  console.log(`watchdog: budget ${ledger().budget == null ? 'not set' : '$' + ledger().budget}; checks every 5 min (ctrl+c to stop)`);
  for (;;) {
    const l = ledger();
    for (const p of l.pods.filter((x) => !x.endedAt)) {
      if (hoursSince(p.startedAt) > p.plannedHours + 0.15) { console.log(`${p.name} over its ${p.plannedHours} h`); await terminate(p, l); }
    }
    const spentNow = l.pods.reduce((a, p) => a + p.pricePerHr * (p.endedAt ? p.hoursRun : hoursSince(p.startedAt)), 0);
    if (l.budget != null && spentNow > l.budget - 2) { console.log(`spend $${spentNow.toFixed(2)} near the $${l.budget} cap: terminating everything`); for (const p of l.pods.filter((x) => !x.endedAt)) await terminate(p, l); }
    console.log(`${new Date().toISOString().slice(11, 16)} live ${l.pods.filter((x) => !x.endedAt).length} · spent so far ~$${spentNow.toFixed(2)} of $${l.budget}`);
    await new Promise((r) => setTimeout(r, 300000));
  }
} else {
  console.log(readFileSync(fileURLToPath(import.meta.url), 'utf8').split('\n').filter((l) => l.startsWith('//')).join('\n'));
}
