// pod.mjs with the RunPod key read from a separate key file instead of the environment or this repo's .env:
// RUNPOD_KEY_FILE names a file with a RUNPOD_API_KEY=<key> line (the key is never printed). Every argument goes to
// pod.mjs unchanged, with its ledger and cap rules (BUDGET_USD sets the cap of a new ledger; RUNPOD_ACCOUNT its file).
import { readFileSync, existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, dirname } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const file = (process.env.RUNPOD_KEY_FILE || '').replace(/^~(?=[\\/])/, homedir());
if (!file || !existsSync(file)) {
  console.error('set RUNPOD_KEY_FILE to a file with a RUNPOD_API_KEY= line (or run pod.mjs with RUNPOD_API_KEY set)');
  process.exit(1);
}
const k = readFileSync(file, 'utf8').match(/^RUNPOD_API_KEY=(.*)$/m)?.[1]?.trim().replace(/^["']|["']$/g, '');
if (!k) { console.error(`RUNPOD_API_KEY not found in ${file}`); process.exit(1); }
const r = spawnSync(process.execPath, [join(dirname(fileURLToPath(import.meta.url)), 'pod.mjs'), ...process.argv.slice(2)],
  { stdio: 'inherit', env: { ...process.env, RUNPOD_API_KEY: k } });
process.exit(r.status ?? 1);
