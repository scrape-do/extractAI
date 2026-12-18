// Client for the local Laya service (ai/service.py), and its launcher.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.env.SCRAPE_AI_LAYA_PORT || 8766);
export const LAYA = `http://127.0.0.1:${PORT}`;

export async function health() {
  try {
    const r = await fetch(`${LAYA}/health`, { signal: AbortSignal.timeout(3000) });
    return { up: true, ...(await r.json()) };
  } catch { return { up: false }; }
}

export async function parse({ html, url, memory, question, verify }) {
  const res = await fetch(`${LAYA}/parse`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ html, url, memory, question, verify }),
    signal: AbortSignal.timeout(300000),
  });
  const j = await res.json();
  if (!res.ok) throw new Error(`Laya service: ${j.error || res.status}`);
  return j;
}

// Start ai/service.py with the project venv unless one is already listening.
export async function ensureService() {
  if ((await health()).up) return null;
  const py = [join(ROOT, '.venv', 'Scripts', 'python.exe'), join(ROOT, '.venv', 'bin', 'python')].find(existsSync);
  if (!py) { console.warn('Laya: no .venv found, AI layer disabled (see README)'); return null; }
  const child = spawn(py, [join(ROOT, 'ai', 'service.py')], { cwd: ROOT, stdio: ['ignore', 'inherit', 'inherit'], env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
  process.on('exit', () => child.kill());
  for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { child.kill(); process.exit(0); });
  return child;
}
