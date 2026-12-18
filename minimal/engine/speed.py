"""SPEED=1 (17 Dec 2026, off by default): on a CPU, the questions of a model call get one encoder pass each when the
call would otherwise carry 10% or more padding, so no row is padded to the longest row of the call. Same questions,
same options, same page text.

Why: on a CPU the encoder's time follows the tokens it reads, and a call pads every row to its longest one (on product
pages about a fifth of the tokens read were padding). Rows read alone skip that padding.

Read at every model call (engine._speed_on()). With SPEED unset or "0" this module is not even imported and the engine
is unchanged. On a GPU nothing changes with the switch on: one pass per call stays faster there (each pass has a
fixed launch cost), and nothing else was found that keeps every answer.

Not bit-identical: another batch shape picks other matrix kernels, so the model's raw scores move in the last bits
(largest change measured on product passes: 1.2e-5 of a logit). Checked with the switch on against off on stored pages
of every page type, every field value compared (the speed report of 17 Dec 2026).
"""
import os


def on():
    return os.environ.get("SPEED", "0").strip() not in ("", "0")


MIN_PAD = 0.10   # split a call only when padding is at least this share of its tokens (below ~5% a split is slower)


def _padding(agent, state, questions, max_len):
    """Share of padding tokens the call would carry as one batch (its rows tokenized as Laya will); None if unknown."""
    try:
        ids = list(questions)
        for qid in ids:
            agent._check_question(qid, questions[qid])
        internal = {qid: agent._to_internal(questions[qid]) for qid in ids}
        lens = [len(it["ids"]) for it in agent._encode_state(state, ids, internal, max_len=max_len)]
        return 1.0 - sum(lens) / (len(lens) * max(lens))
    except Exception:   # an odd question: the call goes as it is (and raises there as it always did)
        return None


def predict(agent, state, questions, max_len=None):
    """agent.predict(state, questions, max_len=max_len); on a CPU, when padding would be at least MIN_PAD of the
    call's tokens, one pass per question and the answers joined."""
    kw = {"max_len": max_len} if max_len else {}
    if (on() and len(questions) > 1 and getattr(agent, "device", None) is not None and agent.device.type == "cpu"
            and (_padding(agent, state, questions, max_len) or 0.0) >= MIN_PAD):
        answers = {}
        for qid, q in questions.items():
            r = agent.predict(state, {qid: q}, **kw)
            answers.update(r.get("answers", r))
        return {"model": "laya-rl-agent", "answers": answers}
    return agent.predict(state, questions, **kw)
