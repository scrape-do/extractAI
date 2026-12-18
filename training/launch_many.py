"""Several training runs at once on rented GPUs: one pod per run, all described in one plan file.

  python training/launch_many.py plan    --plan <plan.json>              what each run trains on, hours, cost; nothing is rented
  python training/launch_many.py stage   --plan <plan.json> [--run a1]   build each run's upload folder (no network)
  python training/launch_many.py up      --plan <plan.json> --run a1     rent, upload, set up, start training
  python training/launch_many.py status  --plan <plan.json>              one block per started run
  python training/launch_many.py collect --plan <plan.json> --run a1     when training is done: pull model + logs, delete the pod
  python training/launch_many.py down    --plan <plan.json> --run a1     delete the pod now

Why not launch_runpod.py in a loop: it stages every run in the same folder, trains only <round>/rows/train.jsonl, waits
for its one pod, and uploads the whole repo. Here every run has its own upload folder (`job-<run>`: three scripts, the
row files it needs, its own train.sh), so runs never share a file and nothing else from this PC is uploaded.

Money: every pod is rented through runpod/pod.mjs, which refuses a pod that does not fit the budget left in
runpod/ledger.json, and every pod deletes itself after its booked hours even if this PC is off. `up` deletes its pod
again when any step before training fails. `collect` deletes the pod only after the model is on this disk.

Plan file:
  {"round": "<round folder>", "work": "<local folder for upload folders and results>", "pod_cli": "runpod/pod.mjs",
   "gpu": "4090", "cloud": "community", "epochs": 3, "base": "multilingual", "laya": "0.3.28", "margin": 1.6,
   "runs": [{"name": "a1", "files": ["old"], "seed": 1}, ...]}
`files` are keys of <round>/rows/combos.json "files" (path, lines); several keys are concatenated on the pod.
Per run, optional: "epochs", "trainer_args" {"encoder_lr": 1.5e-5} (finetune_laya.py options), "set" {"label_smoothing": 0.1}
(any other laya.train.TrainConfig field, through finetune_seed.py --set), "laya" (another package version for this run).
Plan, optional: "base_revision" = the Hugging Face commit of convaiinnovations/laya to train from (default: latest).
"""
import argparse
import calendar
import json
import math
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

RATE_4090 = 110514 * 3 / (110 * 60)   # questions x epochs per second on one RTX 4090 (prod-v5, measured)
OVERHEAD_H = 0.75                      # boot, setup, upload, the before/after scoring, pull (estimate)
CODE = ("training/finetune_seed.py", "runpod/finetune_laya.py")
GPU_NAMES = {"4090": "RTX 4090", "5090": "RTX 5090", "3090": "RTX 3090", "a40": "A40", "a6000": "A6000", "l4": "NVIDIA L4"}


def load_plan(path):
    p = json.load(open(path, encoding="utf-8"))
    p["combos"] = json.load(open(os.path.join(p["round"], "rows", "combos.json"), encoding="utf-8"))["files"]
    for r in p["runs"]:                      # a key that combos.json does not list is <round>/rows/<key>.jsonl (dev, test)
        for k in list(r["files"]) + [p.get("dev", "dev")]:
            if k not in p["combos"]:
                path = os.path.join(p["round"], "rows", k + ".jsonl")
                if not os.path.exists(path):
                    sys.exit(f"run {r['name']}: no row file for '{k}' (not in combos.json, and {path} does not exist)")
                p["combos"][k] = {"path": path, "lines": sum(1 for _ in open(path, encoding="utf-8"))}
    for r in p["runs"]:
        r["model_id"] = r.get("model_id") or f"{p.get('prefix', 'run')}-{r['name']}"
        r["pod"] = ("t-" + r["model_id"])[:24]
        r["job"] = os.path.join(p["work"], "stage", "job-" + r["name"])
        r["out"] = os.path.join(p["work"], "runs", r["name"])
    return p


def questions_of(entry, cache={}):
    """Questions in a row file: combos.json's number when it has one, else counted (and remembered next to the plan)."""
    if entry.get("questions"):
        return entry["questions"]
    path = entry["path"]
    if path not in cache:
        n = 0
        with open(path, encoding="utf-8") as f:
            for line in f:
                n += len(json.loads(line)["expected"])
        cache[path] = n
    return cache[path]


def sized(plan, run):
    q = sum(questions_of(plan["combos"][k]) for k in run["files"])
    epochs = run.get("epochs", plan.get("epochs", 3))
    train_h = q * epochs / RATE_4090 / 3600
    booked = max(1.0, math.ceil((train_h + OVERHEAD_H) * plan.get("margin", 1.6) * 4) / 4)
    return q, train_h, booked


def live_price(plan):
    if plan.get("price"):
        return float(plan["price"]), "given in the plan"
    r = subprocess.run(["node", plan["pod_cli"], "gpus"], cwd=lib.REPO, capture_output=True, text=True, timeout=90)
    key = "secure $" if plan.get("cloud", "community") == "secure" else "community $"
    for line in r.stdout.splitlines():
        if GPU_NAMES.get(plan["gpu"], plan["gpu"]) in line and key in line:
            try:
                return float(line.split(key)[1].split("/h")[0]), "live RunPod price"
            except ValueError:
                pass
    return None, "no live price"


def ledger_left():
    p = os.path.join(lib.REPO, "runpod", "ledger.json")
    if not os.path.exists(p):
        return None
    led = json.load(open(p, encoding="utf-8"))
    now = time.time()

    def cost(x):
        if x.get("endedAt"):
            return x["pricePerHr"] * x["hoursRun"]
        age = (now - calendar.timegm(time.strptime(x["startedAt"][:19], "%Y-%m-%dT%H:%M:%S"))) / 3600   # startedAt is UTC
        return x["pricePerHr"] * max(x["plannedHours"], age)
    spent = sum(cost(x) for x in led.get("pods", []))
    return round(led.get("budget", 0) - spent, 2), led.get("budget", 0)


def pod(plan, *args, capture=False, timeout=None):
    cmd = ["node", plan["pod_cli"], *args]
    try:
        if capture:
            r = subprocess.run(cmd, cwd=lib.REPO, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
            return r.returncode, (r.stdout or "") + (r.stderr or "")
        print("  $ " + " ".join(cmd), flush=True)
        return subprocess.run(cmd, cwd=lib.REPO, timeout=timeout).returncode, ""
    except subprocess.TimeoutExpired:      # a hung ssh must never leave `up` without its clean-up
        return 124, f"timed out after {timeout} s"


def cmd_plan(plan, a):
    price, src = live_price(plan)
    left = ledger_left()
    print(f"GPU {plan['gpu']} ({plan.get('cloud', 'community')}) at ${price}/h ({src}); base {plan['base']}, laya {plan['laya']}, "
          f"margin x{plan.get('margin', 1.6)} on the booked hours")
    print("| run | trains on | questions | epochs | training h (est.) | booked h | most it can cost |\n|---|---|---:|---:|---:|---:|---:|")
    tot_b = tot_e = 0.0
    for r in plan["runs"]:
        q, th, booked = sized(plan, r)
        tot_b += booked * (price or 0)
        tot_e += (th + OVERHEAD_H) * (price or 0)
        print(f"| {r['name']} | {' + '.join(r['files'])} (seed {r.get('seed', 1)}, laya {r.get('laya', plan['laya'])}) | {q} | {r.get('epochs', plan.get('epochs', 3))} | "
              f"{th:.2f} | {booked} | ${booked * (price or 0):.2f} |")
    print(f"expected spend ${tot_e:.2f} (estimate); most the booked hours can cost ${tot_b:.2f}")
    if left:
        print(f"budget left in runpod/ledger.json: ${left[0]} of ${left[1]} -> " + ("FITS" if tot_b <= left[0] else "DOES NOT FIT: pod.mjs will refuse"))


def stage_run(plan, r):
    job = r["job"]
    shutil.rmtree(job, ignore_errors=True)
    os.makedirs(os.path.join(job, "rows"))
    for rel in CODE:
        dst = os.path.join(job, "scrape-ai", rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(lib.REPO, rel), dst)
    names = []
    for k in list(r["files"]) + [plan.get("dev", "dev")]:
        e = plan["combos"][k]
        dst = os.path.join(job, "rows", k + ".jsonl")
        if not os.path.exists(dst):
            try:
                os.link(os.path.realpath(e["path"]), dst)   # same drive: no second copy
            except OSError:
                shutil.copy(e["path"], dst)
        names.append((k, e["lines"]))
    train_keys, dev_key = names[:-1], names[-1][0]
    names = list(dict.fromkeys(names))
    J, mid = f"/workspace/job-{r['name']}", r["model_id"]
    epochs = r.get("epochs", plan.get("epochs", 3))
    extra = "".join(f" --{k.replace('_', '-')} {v}" for k, v in (r.get("trainer_args") or {}).items())
    sets = "".join(f" --set {k}={v}" for k, v in (r.get("set") or {}).items())   # TrainConfig fields (label_smoothing)
    sh = ["#!/usr/bin/env bash", f"# {mid}: {' + '.join(r['files'])}, seed {r.get('seed', 1)} (generated by training/launch_many.py)",
          "set -o pipefail", f"J={J}; L=/workspace/logs; mkdir -p $L /workspace/ckpt",
          'check() { n=$(wc -l < "$1"); [ "$n" -eq "$2" ] || { echo "ROUND-FAILED: $1 has $n lines, expected $2"; exit 1; }; }']
    sh += [f"check $J/rows/{k}.jsonl {n}" for k, n in names]
    if len(train_keys) > 1:
        sh += ["cat " + " ".join(f"$J/rows/{k}.jsonl" for k, _ in train_keys) + " > $J/rows/train.jsonl",
               f"check $J/rows/train.jsonl {sum(n for _, n in train_keys)}"]
        train = "$J/rows/train.jsonl"
    else:
        train = f"$J/rows/{train_keys[0][0]}.jsonl"
    sh += ["cd $J/scrape-ai && . /workspace/venv-laya/bin/activate"]
    base = plan["base"]
    if base == "multilingual" and plan.get("base_revision"):   # the public base at one fixed revision, not "latest"
        sh += ["BASE=$(python -c \"from huggingface_hub import snapshot_download; "
               f"print(snapshot_download('convaiinnovations/laya', revision='{plan['base_revision']}'))\")/multilingual",
               "[ -s $BASE/model.safetensors ] || { echo \"ROUND-FAILED: base model not downloaded ($BASE)\"; exit 1; }",
               "echo \"base $BASE $(sha256sum $BASE/model.safetensors | cut -c1-20)\""]
        base = "$BASE"
    sh += [f"python -u training/finetune_seed.py --seed {r.get('seed', 1)}{sets} -- --train {train} --test $J/rows/{dev_key}.jsonl "
           f"--base {base} --out /workspace/ckpt/{mid} --epochs {epochs}{extra} > $L/train.log 2>&1 "
           "|| { echo \"ROUND-FAILED: trainer: $(tail -c 600 $L/train.log | tr '\\r' '\\n' | tail -4)\"; exit 1; }",
           f"rm -rf /workspace/ckpt/{mid}/checkpoint_latest",
           f"[ -s /workspace/ckpt/{mid}/report.json ] || {{ echo 'ROUND-FAILED: no report.json'; exit 1; }}",
           "echo \"scores on the dev rows: $(grep -E '^(before|after)' $L/train.log | tr '\\n' ' ')\"",
           f"du -sh /workspace/ckpt/{mid} | tr '\\t' ' '", "echo ROUND-TRAIN-OK"]
    setup = ["#!/usr/bin/env bash", "# training-only pod: the same torch build as runpod/setup.sh, Laya pinned to the serving version",
             "set -euo pipefail", "cd /workspace", "command -v uv >/dev/null || pip install -q uv",
             "export HF_XET_HIGH_PERFORMANCE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300",
             "[ -d venv-laya ] || uv venv -q venv-laya --python 3.11", ". venv-laya/bin/activate",
             "# some hosts reach the wheel servers badly: a download that times out is tried again before the pod is given up",
             'for i in 1 2 3 4; do uv pip install -q --reinstall-package torch "torch==2.14.1" --index-url https://download.pytorch.org/whl/cu126 && break; '
             'echo "torch download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done',
             f'for i in 1 2 3 4; do uv pip install -q "laya[serve]=={r.get("laya", plan["laya"])}" huggingface_hub && break; '
             'echo "laya download failed (try $i)"; sleep 15; [ $i = 4 ] && exit 1; done',
             "python -c \"import torch, laya, importlib.metadata as m; print('laya', m.version('laya'), 'torch', torch.__version__, "
             "'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))\"",
             "nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader", "echo SETUP-OK"]
    for name, lines in (("train.sh", sh), ("setup.sh", setup)):
        open(os.path.join(job, name), "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(job) for f in fs)
    print(f"staged {r['name']}: {job} ({size / 1e6:.0f} MB before compression; files: {', '.join(k for k, _ in names)})")


def state_of(r):
    p = os.path.join(r["out"], "state.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def save_state(r, **kw):
    s = state_of(r)
    s.update(kw)
    lib.write_json(os.path.join(r["out"], "state.json"), s)


def cmd_up(plan, r, a):
    if state_of(r).get("stage") in ("training", "collected"):
        sys.exit(f"{r['name']} is already {state_of(r)['stage']}")
    if not os.path.exists(os.path.join(r["job"], "train.sh")):
        stage_run(plan, r)
    q, th, booked = sized(plan, r)
    os.makedirs(r["out"], exist_ok=True)
    args = ["up", r["pod"], "--gpu", plan["gpu"], "--hours", str(booked), "--disk", str(plan.get("disk", 40))]
    if plan.get("cloud", "community") == "secure":
        args += ["--cloud", "secure"]
    code, out = pod(plan, *args, capture=True, timeout=300)
    print(out.strip()[-500:], flush=True)
    if code != 0:
        why = "no machine free" if "SUPPLY_CONSTRAINT" in out else "refused by the budget" if "REFUSED" in out else "the RunPod call failed"
        sys.exit(f"STOP: no pod for {r['name']} ({why})")
    machine = ""
    try:                                      # the physical host this pod landed on (pod.mjs writes it into the ledger)
        led = json.load(open(os.path.join(lib.REPO, "runpod", "ledger.json"), encoding="utf-8"))
        machine = next((x.get("machine", "") for x in led["pods"] if x["name"] == r["pod"] and not x.get("endedAt")), "")
    except (OSError, ValueError, KeyError):
        pass
    bad_path = os.path.join(plan["work"], "bad_machines.json")
    bad = json.load(open(bad_path, encoding="utf-8")) if os.path.exists(bad_path) else {}
    save_state(r, stage="rented", pod=r["pod"], machine=machine, booked_hours=booked, started=time.strftime("%Y-%m-%d %H:%M:%S"), questions=q)

    def fail(why, bad_machine=False):         # the pod goes first: nothing before `down` may raise
        pod(plan, "down", r["pod"])
        save_state(r, stage="failed", why=why)
        if bad_machine and machine:
            bad[machine] = time.strftime("%Y-%m-%d %H:%M ") + why[:160]
            lib.write_json(bad_path, bad)
        print(f"STOP {r['name']}: {why}; the pod was deleted")
        sys.exit(1)
    if machine and machine in bad:            # RunPod handed out a host that already failed: give it back at once
        fail(f"BAD-MACHINE {machine} again ({bad[machine][:80]})")
    for i in range(28):                       # a healthy pod answers SSH within 2 min; give it 7
        code, out = pod(plan, "run", r["pod"], "echo SSH-OK", capture=True, timeout=60)
        if "SSH-OK" in out:
            break
        time.sleep(15)
    else:
        fail(f"BAD-MACHINE {machine}: SSH never came up in 7 min", bad_machine=True)
    # Does the GPU start at all? Asked with the image's own torch, before the upload and the 4-minute setup.
    code, out = pod(plan, "run", r["pod"], "nvidia-smi --query-gpu=name,driver_version --format=csv,noheader; "
                    "python -c 'import torch; torch.zeros(1).cuda(); print(torch.cuda.device_count() * 424242)' 2>&1 | tail -2", capture=True, timeout=180)
    print("gpu check: " + " / ".join(x.strip()[-160:] for x in out.strip().splitlines()[-3:]), flush=True)
    if "424242" not in out and "No module named" not in out and "not found" not in out:
        fail(f"BAD-MACHINE {machine}: the GPU does not start: " + out.strip()[-160:], bad_machine=True)
    save_state(r, gpu_check=out.strip()[-200:])
    if pod(plan, "push", r["pod"], r["job"])[0] != 0:
        fail("upload failed")
    J = f"/workspace/job-{r['name']}"
    code, out = pod(plan, "run", r["pod"], f"bash {J}/setup.sh > /workspace/setup.log 2>&1; tail -4 /workspace/setup.log", capture=True, timeout=1500)
    print(out.strip()[-600:])
    if "SETUP-OK" not in out:
        fail(f"setup did not finish (machine {machine}): " + out.strip()[-200:], bad_machine="CUDA" in out)
    pod(plan, "run", r["pod"], f"mkdir -p /workspace/logs && (setsid nohup bash {J}/train.sh > /workspace/logs/round.log 2>&1 < /dev/null &) ; sleep 2; echo STARTED")
    # train.sh downloads the base model (about 1 min) before the trainer writes train.log: wait for the log, up to 8 min.
    out = ""
    for i in range(16):
        time.sleep(30)
        code, out = pod(plan, "run", r["pod"], "tail -c 300 /workspace/logs/round.log | tr '\\r' '\\n' | tail -2; ls /workspace/logs; "
                        "echo ALIVE=$(pgrep -fc 'job-.*/train.sh')", capture=True, timeout=60)
        if "ROUND-FAILED" in out or "train.log" in out or "ALIVE=0" in out:
            break
    if "ROUND-FAILED" in out or "train.log" not in out:
        fail("training did not start: " + out.strip()[-300:])
    save_state(r, stage="training", gpu_line=out.strip()[-200:])
    print(f"UP-OK {r['name']}: training on {r['pod']}, booked {booked} h")


def cmd_status(plan, a):
    for r in plan["runs"]:
        s = state_of(r)
        if not s:
            continue
        line = f"{r['name']:8s} {s.get('stage', '?'):10s} started {s.get('started', '')[5:16]} booked {s.get('booked_hours')} h"
        if s.get("stage") == "training":
            code, out = pod(plan, "run", r["pod"], "tail -3 /workspace/logs/round.log; echo ---; tail -c 500 /workspace/logs/train.log | tr '\\r' '\\n' | tail -2",
                            capture=True, timeout=60)
            out = out.strip()
            line += " | " + ("DONE" if "ROUND-TRAIN-OK" in out else "FAILED" if "ROUND-FAILED" in out else "running" if code == 0 else "NO ANSWER")
            line += "\n      " + " / ".join(x.strip()[-170:] for x in out.splitlines() if x.strip())[-520:]
        print(line, flush=True)


def cmd_collect(plan, r, a):
    s = state_of(r)
    if s.get("stage") != "training":
        sys.exit(f"{r['name']} is not training (stage {s.get('stage')})")
    # One collector per run: a pull can take 25 min on a host with a slow uplink, and several watchers may run side by side.
    lock = os.path.join(r["out"], "collect.lock")
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        if time.time() - os.path.getmtime(lock) < 5400:
            sys.exit(f"{r['name']} is being collected by another process")
        os.utime(lock)                        # left behind by a collector that died: take it over
    try:
        _collect(plan, r, a)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _collect(plan, r, a):
    code, out = pod(plan, "run", r["pod"], "tail -4 /workspace/logs/round.log", capture=True, timeout=60)
    done, failed = "ROUND-TRAIN-OK" in out, "ROUND-FAILED" in out
    if not (done or failed or a.force):
        sys.exit(f"{r['name']} is still training: {out.strip()[-200:]}")
    pod(plan, "pull", r["pod"], "/workspace/logs", r["out"])
    if done:
        pod(plan, "pull", r["pod"], f"/workspace/ckpt/{r['model_id']}", r["out"])
        model = os.path.join(r["out"], r["model_id"])
        big = [f for d, _, fs in os.walk(model) for f in fs if os.path.getsize(os.path.join(d, f)) > 100e6] if os.path.isdir(model) else []
        if not big or not os.path.exists(os.path.join(model, "report.json")):
            sys.exit(f"STOP: the model did not arrive in {model}; the pod is still up, run collect again")
        save_state(r, stage="collected", model=model, pod_tail=out.strip()[-400:])
    else:
        save_state(r, stage="failed", pod_tail=out.strip()[-400:])
    pod(plan, "down", r["pod"])
    print(("COLLECT-OK " if done else "COLLECTED-LOGS-ONLY ") + r["name"])


def main():
    for s in (sys.stdout, sys.stderr):       # pod logs carry progress-bar characters; a Windows console codepage cannot print them
        s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "stage", "up", "status", "collect", "down"])
    ap.add_argument("--plan", required=True)
    ap.add_argument("--run", default="")
    ap.add_argument("--force", action="store_true", help="collect: take the logs of a run that has not printed its last line")
    a = ap.parse_args()
    plan = load_plan(a.plan)
    runs = [r for r in plan["runs"] if not a.run or r["name"] == a.run]
    if a.run and not runs:
        sys.exit(f"no run named {a.run} in the plan")
    if a.cmd == "plan":
        cmd_plan(plan, a)
    elif a.cmd == "stage":
        for r in runs:
            stage_run(plan, r)
    elif a.cmd == "status":
        cmd_status(plan, a)
    else:
        if not a.run:
            sys.exit(f"{a.cmd} needs --run")
        if a.cmd == "up":
            cmd_up(plan, runs[0], a)
        elif a.cmd == "collect":
            cmd_collect(plan, runs[0], a)
        else:
            pod(plan, "down", runs[0]["pod"])
            save_state(runs[0], stage="down")


if __name__ == "__main__":
    main()
