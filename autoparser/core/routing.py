"""The routing state machine, as pure functions over a key's counters (no I/O, unit-tested).

States: LEARNING -> BUILDING -> ACTIVE <-> DEGRADED -> REPAIRING -> ACTIVE ... ; LAYA_ONLY when the job budget of a
key is used up. Laya serves LEARNING, BUILDING, REPAIRING and LAYA_ONLY; the parser serves ACTIVE and DEGRADED and
every K-th of those requests also runs Laya ("both") for an overlap check.
"""
from dataclasses import asdict, dataclass, field

LEARNING, BUILDING, ACTIVE, DEGRADED, REPAIRING, LAYA_ONLY = "LEARNING", "BUILDING", "ACTIVE", "DEGRADED", "REPAIRING", "LAYA_ONLY"
PARSER_STATES = (ACTIVE, DEGRADED)


@dataclass
class KeyState:
    state: str = LEARNING
    k: int = 25
    n_requests: int = 0
    n_since_check: int = 0
    parser_version: int = 0
    good_streak: int = 0
    bad_streak: int = 0
    jobs: int = 0
    samples_seen: int = 0       # Laya samples ever put on this key's stack
    retry_at: int = 0           # samples_seen at which a failed job is retried
    pending_repair: bool = False  # REPAIRING, waiting for enough samples (e.g. after a restart emptied the stack)
    events: list = field(default_factory=list, repr=False)

    def to_dict(self):
        d = asdict(self)
        d.pop("events")
        return d


def next_rung(k, ladder):
    """The rung above k (k itself when at the top or off the ladder above it)."""
    for r in ladder:
        if r > k:
            return r
    return k


def route(ks):
    """Which engine serves the next request, and the counters after it. Mutates ks; returns laya|parser|both."""
    ks.n_requests += 1
    if ks.state not in PARSER_STATES:
        return "laya"
    ks.n_since_check += 1
    if ks.n_since_check >= ks.k:
        ks.n_since_check = 0
        return "both"
    return "parser"


def peek(ks):
    """The route the next request would take, without counting it (laya|parser|both)."""
    if ks.state not in PARSER_STATES:
        return "laya"
    return "both" if ks.n_since_check + 1 >= ks.k else "parser"


def wants_job(ks, available, s):
    """After a Laya sample landed on the stack (available = samples held with HTML): 'create' | 'repair' | None.
    Moves the state to BUILDING / REPAIRING (or LAYA_ONLY when the key's job budget is used up)."""
    if ks.state == REPAIRING and ks.pending_repair:
        if available < s["N_LEARN"]:
            return None
        ks.pending_repair = False
        ks.jobs += 1
        return "repair"
    if ks.state != LEARNING:
        return None
    if available < s["N_LEARN"] or ks.samples_seen < ks.retry_at:
        return None
    if ks.jobs >= s["MAX_JOBS_PER_KEY"]:
        ks.state = LAYA_ONLY
        ks.events.append(("state", LEARNING, LAYA_ONLY, "job budget used"))
        return None
    reason = "repair" if ks.parser_version > 0 else "create"
    ks.state = BUILDING if reason == "create" else REPAIRING
    ks.jobs += 1
    ks.events.append(("state", LEARNING, ks.state, reason))
    return reason


def on_check(ks, ov, s):
    """Apply one overlap check. Mutates ks; returns 'repair' when a repair job must start, else None."""
    ladder = s["K_LADDER"]
    before_state, before_k = ks.state, ks.k
    action = None
    if ov >= s["OVERLAP_HIGH"]:
        ks.good_streak += 1
        ks.bad_streak = 0
        if ks.state == DEGRADED:
            ks.state = ACTIVE
        if ks.good_streak >= s["GOOD_STREAK_UP"]:
            ks.k = next_rung(ks.k, ladder)
            ks.good_streak = 0
    elif ov >= s["OVERLAP_LOW"]:
        ks.good_streak = 0
        ks.bad_streak = 0
    else:
        ks.good_streak = 0
        ks.bad_streak += 1
        ks.k = ladder[0]
        ks.state = DEGRADED
        if ov < s["OVERLAP_BREAK"] or ks.bad_streak >= s["BAD_STREAK_REPAIR"]:
            if ks.jobs >= s["MAX_JOBS_PER_KEY"]:
                ks.state = LAYA_ONLY
            else:
                ks.state = REPAIRING
                ks.jobs += 1
                action = "repair"
            ks.bad_streak = 0
    if ks.k != before_k:
        ks.events.append(("k", before_k, ks.k, f"overlap {ov:.2f}"))
    if ks.state != before_state:
        ks.events.append(("state", before_state, ks.state, f"overlap {ov:.2f}"))
    return action


def defer_repair(ks):
    """A repair was triggered but the stack is too thin to write from: stay REPAIRING (Laya serves and fills the
    stack); wants_job() starts the repair once N_LEARN samples are held."""
    ks.jobs -= 1
    ks.pending_repair = True


def on_job_done(ks, ok, reason, version, s):
    """A create/repair job finished. ok: the new parser passed validation."""
    before = ks.state
    if ok:
        ks.state = ACTIVE
        ks.parser_version = version
        ks.k = s["K_START"] if reason == "create" else s["K_AFTER_REPAIR"]
        ks.n_since_check = 0
        ks.good_streak = ks.bad_streak = 0
    else:
        ks.state = LEARNING
        ks.retry_at = ks.samples_seen + s["N_LEARN"]  # collect N_LEARN fresh samples, then try again
    ks.events.append(("state", before, ks.state, f"{reason} {'ok' if ok else 'failed'}"))
