"""Run a comparison job folder on one rented GPU and bring its small results back. Every pod call goes through
runpod/pod.mjs: it refuses a pod that does not fit the budget left in runpod/ledger.json, and every pod deletes itself
after its booked hours even if your computer is off.

  python decision_bench/pod_bake.py up      --pod bk-a --job <job folder> --script "run_full.sh my-run 1 rows.jsonl" --gpu 4090 --hours 2.5 [--cloud secure]
  python decision_bench/pod_bake.py status  --pod bk-a
  python decision_bench/pod_bake.py collect --pod bk-a --out <local folder> [--keep]     pull out/ and logs/, then delete the pod
  python decision_bench/pod_bake.py down    --pod bk-a

`up` deletes its pod again when any step before the job starts fails (no SSH, a GPU that does not start, a failed
upload or setup). The job folder holds scripts, training rows and answer-free questions only: no key, no secret, no
serving code. Nothing but out/ and logs/ comes back; trained weights stay on the pod and go with it.
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JOB = "/workspace/job-bake"


def pod(*args, capture=True, timeout=None):
    cmd = ["node", os.path.join(REPO, "runpod", "pod.mjs"), *args]
    try:
        r = subprocess.run(cmd, cwd=REPO, capture_output=capture, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:   # a hung ssh must never leave `up` without its clean-up
        return 124, "TIMEOUT"
    return r.returncode, ((r.stdout or "") + (r.stderr or "")) if capture else ""


def cmd_up(a):
    if os.path.basename(os.path.normpath(a.job)) != "job-bake":
        sys.exit("the job folder must be named job-bake (the scripts on the pod expect /workspace/job-bake)")
    for need in ("setup.sh", a.script.split()[0]):   # --script "run_full.sh my-run 1 rows.jsonl": the file and its arguments
        if not os.path.exists(os.path.join(a.job, need)):
            sys.exit(f"{a.job} has no {need}")
    args = ["up", a.pod, "--gpu", a.gpu, "--hours", str(a.hours), "--disk", str(a.disk)]
    if a.cloud == "secure":
        args += ["--cloud", "secure"]
    code, out = pod(*args, timeout=300)
    print(out.strip()[-500:], flush=True)
    if code != 0:
        why = "no machine free" if "SUPPLY_CONSTRAINT" in out else "refused by the budget" if "REFUSED" in out else "the RunPod call failed"
        sys.exit(f"STOP: no pod for {a.pod} ({why})")

    def fail(why):   # the pod goes first: nothing before `down` may raise
        print(pod("down", a.pod)[1].strip()[-200:])
        print(f"STOP {a.pod}: {why}; the pod was deleted")
        sys.exit(1)
    for _ in range(28):   # a healthy pod answers SSH within 2 min; give it 7
        code, out = pod("run", a.pod, "echo SSH-OK", timeout=60)
        if "SSH-OK" in out:
            break
        time.sleep(15)
    else:
        fail("SSH never came up in 7 min")
    code, out = pod("run", a.pod, "nvidia-smi --query-gpu=name,driver_version --format=csv,noheader; "
                    "python -c 'import torch; torch.zeros(1).cuda(); print(torch.cuda.device_count() * 424242)' 2>&1 | tail -2", timeout=180)
    print("gpu check: " + " / ".join(x.strip()[-160:] for x in out.strip().splitlines()[-3:]), flush=True)
    if "424242" not in out and "No module named" not in out and "not found" not in out:
        fail("the GPU does not start: " + out.strip()[-160:])
    code, out = pod("push", a.pod, a.job, timeout=1800)
    print(out.strip()[-200:], flush=True)
    if code != 0:
        fail("upload failed")
    code, out = pod("run", a.pod, f"bash {JOB}/setup.sh > /workspace/setup.log 2>&1; tail -4 /workspace/setup.log", timeout=1500)
    print(out.strip()[-600:], flush=True)
    if "SETUP-OK" not in out:
        fail("setup did not finish: " + out.strip()[-200:])
    # The start is one more ssh call, and that one can fail on its own (it did not get through, nothing
    # checked it, and a rented machine sat idle until someone looked). Check it and retry it. The line is safe to
    # repeat: the job starts only while it has no run.log yet.
    for i in range(4):
        code, out = pod("run", a.pod, f"mkdir -p {JOB}/logs && ([ -e {JOB}/logs/run.log ] || (setsid nohup bash {JOB}/{a.script} > {JOB}/logs/run.log 2>&1 < /dev/null &)) ; "
                        f"sleep 2; [ -e {JOB}/logs/run.log ] && echo STARTED", timeout=90)
        if "STARTED" in out:
            break
        print(f"start did not get through (try {i + 1}): {out.strip()[-160:]}", flush=True)
        time.sleep(15)
    else:
        fail("the start command never got through")
    out = ""
    for _ in range(12):   # the first arm downloads its base before it prints anything: wait for its log, up to 6 min
        time.sleep(30)
        code, out = pod("run", a.pod, f"cat {JOB}/logs/run.log | tail -3; ls {JOB}/logs | tr '\\n' ' '", timeout=60)
        if "ARM-FAILED" in out or "unknown group" in out or out.count(".log") >= 2:
            break
    print(out.strip()[-400:], flush=True)
    if "unknown group" in out or " start " not in out:
        fail("the job did not start: " + out.strip()[-300:])
    print(f"UP-OK {a.pod}: {a.script} running, booked {a.hours} h")


def cmd_status(a):
    code, out = pod("run", a.pod, f"tail -n 14 {JOB}/logs/run.log; echo ---; ls {JOB}/out 2>/dev/null | tr '\\n' ' '; echo; "
                    f"for f in {JOB}/logs/*.log; do [ \"$f\" = {JOB}/logs/run.log ] && continue; echo \"$(basename $f): $(tail -c 160 $f | tr '\\r' '\\n' | tail -n 1)\"; done | tail -n 3; "
                    "nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader", timeout=90)
    print(out.strip()[-1800:])


def cmd_collect(a):
    os.makedirs(a.out, exist_ok=True)
    ok = True
    # an arm that died mid-way can leave its weights behind: they are not results and must not travel
    pod("run", a.pod, f"find {JOB}/out -maxdepth 2 -type d -name ckpt -prune -exec rm -rf {{}} + ; "
        f"find {JOB}/out -maxdepth 2 -type d -name base -prune -exec rm -rf {{}} + ; du -sh {JOB}/out | cut -f1", timeout=120)
    for what in ("out", "logs", "freeze.txt"):
        code, out = pod("pull", a.pod, f"{JOB}/{what}", a.out, timeout=1800)
        if code != 0:
            ok = False
            print(f"pull of {what} failed: {out.strip()[-200:]}")
    got = [d for d in os.listdir(os.path.join(a.out, "out"))] if os.path.isdir(os.path.join(a.out, "out")) else []
    print(f"collected arms: {sorted(got)} -> {a.out}")
    if a.keep:
        return
    if not ok or not got:
        sys.exit("the pod is NOT deleted: something did not come back. Check, then run `down`.")
    print(pod("down", a.pod)[1].strip()[-300:])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["up", "status", "collect", "down"])
    ap.add_argument("--pod", required=True)
    ap.add_argument("--job", default="")
    ap.add_argument("--script", default="")
    ap.add_argument("--gpu", default="h100sxm")
    ap.add_argument("--hours", type=float, default=2.0)
    ap.add_argument("--disk", type=int, default=60)
    ap.add_argument("--cloud", default="community", choices=["community", "secure"])
    ap.add_argument("--out", default="")
    ap.add_argument("--keep", action="store_true", help="collect: leave the pod running")
    a = ap.parse_args()
    if a.cmd == "up":
        cmd_up(a)
    elif a.cmd == "status":
        cmd_status(a)
    elif a.cmd == "collect":
        if not a.out:
            sys.exit("collect needs --out")
        cmd_collect(a)
    else:
        print(pod("down", a.pod)[1].strip()[-300:])


if __name__ == "__main__":
    main()
