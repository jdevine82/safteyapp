"""Learning from past use: ranking, learned phrases, starting points and the library review queue.

This is usage records and ranking, not training an AI model. Nothing becomes a company standard
without an admin approving it, and an unchecked control is never offered to anyone else.
Usage figures improve suggestions; they are never used to score workers.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from ..models import (Control, Hazard, Incident, Job, SuggestionPin, SuggestionRecord, Take5, Take5Control,
                      Take5Hazard, TaskPhrase, TaskType, TaskTypeHazard, User, now)
from .matching import words
from .settings_store import get_setting

RECENT_JOBS = 20  # evidence is "used on X of the last N similar jobs"
HALF_LIFE_DAYS = 120  # older use counts for less
GONE = ("rejected", "retired", "merged")
STOP = {"a", "an", "the", "at", "on", "in", "to", "for", "of", "and", "i", "im", "i'm", "am", "is", "it", "my",
        "we", "are", "about", "job", "doing", "do", "going", "some", "this", "that", "with", "today"}


def _aware(d: datetime | None) -> datetime:
    if d is None:
        return now()
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _decay(at: datetime, t0: datetime) -> float:
    age = max(0.0, (t0 - _aware(at)).total_seconds() / 86400)
    return math.pow(0.5, age / HALF_LIFE_DAYS)


# ---------------------------------------------------------------- ranking
def usage_by_task_type(db: DbSession) -> dict[int, dict]:
    """For each task type: the last N Take 5s and how many used each hazard and control,
    plus a recency-weighted score."""
    t0 = now()
    rows = db.execute(select(Take5.id, Take5.task_type_id, Take5.received_at)
                      .where(Take5.task_type_id.is_not(None)).order_by(Take5.received_at.desc())).all()
    recent: dict[int, list] = defaultdict(list)
    for tid, tt, at in rows:
        if len(recent[tt]) < RECENT_JOBS:
            recent[tt].append((tid, at))
    ids = [tid for lst in recent.values() for tid, _ in lst]
    hz_by_t5: dict[str, set] = defaultdict(set)
    ctl_by_t5: dict[str, set] = defaultdict(set)
    if ids:
        for t5id, hid in db.execute(select(Take5Hazard.take5_id, Take5Hazard.hazard_id)
                                    .where(Take5Hazard.take5_id.in_(ids), Take5Hazard.hazard_id.is_not(None))):
            hz_by_t5[t5id].add(hid)
        for t5id, cid in db.execute(select(Take5Hazard.take5_id, Take5Control.control_id)
                                    .join(Take5Control, Take5Control.take5_hazard_id == Take5Hazard.id)
                                    .where(Take5Hazard.take5_id.in_(ids), Take5Control.control_id.is_not(None))):
            ctl_by_t5[t5id].add(cid)
    out = {}
    for tt, lst in recent.items():
        hz_used, ctl_used = defaultdict(int), defaultdict(int)
        hz_score, ctl_score = defaultdict(float), defaultdict(float)
        for t5id, at in lst:
            w = _decay(at, t0)
            for h in hz_by_t5[t5id]:
                hz_used[h] += 1
                hz_score[h] += w
            for c in ctl_by_t5[t5id]:
                ctl_used[c] += 1
                ctl_score[c] += w
        out[tt] = {"total": len(lst), "hz_used": dict(hz_used), "ctl_used": dict(ctl_used),
                   "hz_score": dict(hz_score), "ctl_score": dict(ctl_score)}
    return out


def pins(db: DbSession) -> dict[int, dict]:
    out: dict[int, dict] = defaultdict(lambda: {"hazard": {}, "control": {}})
    for p in db.scalars(select(SuggestionPin)):
        out[p.task_type_id][p.item_type][p.item_id] = p.mode
    return out


# ---------------------------------------------------------------- learned phrases
def _stem(w: str) -> str:
    """Very light stemming so "swapping", "swapped" and "swaps" match "swap"."""
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            w = w[: -len(suf)]
            if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            break
    return w


def phrase_key(text: str) -> str:
    return " ".join(_stem(w) for w in words(text) if w not in STOP)[:300]


def learn_phrase(db: DbSession, text: str | None, task_type_id: int | None, user_id: int) -> None:
    """A worker described a task in their words and then did a Take 5 for this task type."""
    if not text or not task_type_id:
        return
    key = phrase_key(text)
    if len(key) < 3:
        return
    row = db.scalar(select(TaskPhrase).where(TaskPhrase.phrase == key, TaskPhrase.task_type_id == task_type_id))
    if row:
        row.count += 1
        row.last_used = now()
        if user_id not in (row.users or []):
            row.users = [*(row.users or []), user_id][-20:]
    else:
        db.add(TaskPhrase(phrase=key, task_type_id=task_type_id, count=1, users=[user_id]))


def phrase_scores(db: DbSession, text: str) -> dict[int, float]:
    """Task types whose learned phrases look like this text (word overlap), weighted by use."""
    said = set(phrase_key(text).split())
    if not said:
        return {}
    out: dict[int, float] = defaultdict(float)
    for p in db.scalars(select(TaskPhrase)):
        pw = set(p.phrase.split())
        if not pw:
            continue
        common = len(said & pw)
        # overlap, or most of a short learned phrase appearing in a longer sentence
        sim = max(common / len(said | pw), 0.8 * common / len(pw) if len(pw) >= 2 else 0)
        if sim >= 0.5:
            out[p.task_type_id] += sim * 3 * min(p.count, 3)
    return dict(out)


# ---------------------------------------------------------------- starting point
def starting_point(db: DbSession, user: User, job: Job | None, task_type_id: int | None) -> dict | None:
    """The most similar past Take 5 to start from: same site, then same client, then same task
    by this worker. Only the hazards and controls are copied, never the decision or signatures."""
    base = select(Take5).order_by(Take5.received_at.desc()).limit(1)
    cands = []
    if job is not None:
        if job.address:
            same_site = (select(Job.id).where(func.lower(Job.address) == job.address.lower()))
            cands.append(("same site", base.where(Take5.job_id.in_(same_site))))
        if job.client_id:
            same_client = select(Job.id).where(Job.client_id == job.client_id)
            q = base.where(Take5.job_id.in_(same_client))
            if task_type_id:
                q = q.where(Take5.task_type_id == task_type_id)
            cands.append(("same client", q))
    if task_type_id:
        cands.append(("your last one for this task", base.where(Take5.task_type_id == task_type_id, Take5.user_id == user.id)))
    for why, q in cands:
        t5 = db.scalar(q)
        if not t5:
            continue
        hazards = []
        for h in t5.hazards:
            hz = db.get(Hazard, h.hazard_id) if h.hazard_id else None
            # only items others may see: approved library items, or this worker's own
            if not hz or (hz.status != "approved" and hz.added_by != user.id):
                continue
            ctls = []
            for c in h.controls:
                lib = db.get(Control, c.control_id) if c.control_id else None
                if lib and (lib.status == "approved" or lib.added_by == user.id):
                    ctls.append(lib.id)
            hazards.append({"hazard_id": hz.id, "control_ids": ctls})
        if not hazards:
            continue
        return {"take5_id": t5.id, "number": t5.number, "why": why, "date": t5.received_at.isoformat(),
                "task_type_id": t5.task_type_id, "hazards": hazards}
    return None


# ---------------------------------------------------------------- review queue
def _item_evidence(db: DbSession) -> tuple[dict, dict]:
    """Jobs (Take 5s) and distinct workers for each hazard and control, all time."""
    hz = {hid: (n, w) for hid, n, w in db.execute(
        select(Take5Hazard.hazard_id, func.count(func.distinct(Take5.id)), func.count(func.distinct(Take5.user_id)))
        .join(Take5, Take5.id == Take5Hazard.take5_id).where(Take5Hazard.hazard_id.is_not(None))
        .group_by(Take5Hazard.hazard_id))}
    ctl = {cid: (n, w) for cid, n, w in db.execute(
        select(Take5Control.control_id, func.count(func.distinct(Take5.id)), func.count(func.distinct(Take5.user_id)))
        .join(Take5Hazard, Take5Hazard.id == Take5Control.take5_hazard_id)
        .join(Take5, Take5.id == Take5Hazard.take5_id).where(Take5Control.control_id.is_not(None))
        .group_by(Take5Control.control_id))}
    return hz, ctl


def review_queue(db: DbSession) -> dict:
    min_jobs = int(get_setting(db, "learning_min_jobs"))
    min_workers = int(get_setting(db, "learning_min_workers"))
    names = {u.id: u.name for u in db.scalars(select(User))}
    hz_ev, ctl_ev = _item_evidence(db)

    def ev(n_w):
        n, w = n_w or (0, 0)
        return {"jobs": n, "workers": w, "meets_threshold": n >= min_jobs and w >= min_workers}

    controls = []
    for c in db.scalars(select(Control).where(Control.status == "unchecked").order_by(Control.id)):
        controls.append({"id": c.id, "text": c.text, "level": c.level, "hazard": c.hazard.name, "hazard_id": c.hazard_id,
                         "source": c.source, "added_by": names.get(c.added_by), **ev(ctl_ev.get(c.id)),
                         "merge_options": [{"id": o.id, "text": o.text} for o in c.hazard.controls
                                           if o.status == "approved" and o.id != c.id]})
    hazards = []
    approved_hz = db.scalars(select(Hazard).where(Hazard.status == "approved").order_by(Hazard.name)).all()
    for h in db.scalars(select(Hazard).where(Hazard.status == "unchecked").order_by(Hazard.id)):
        hazards.append({"id": h.id, "name": h.name, "source": h.source, "added_by": names.get(h.added_by),
                        **ev(hz_ev.get(h.id)), "controls": [c.text for c in h.controls if c.status != "rejected"],
                        "merge_options": [{"id": o.id, "text": o.name} for o in approved_hz]})
    for lst in (controls, hazards):
        lst.sort(key=lambda x: (not x["meets_threshold"], -x["jobs"], x["id"]))

    # habits that could become standards: approved hazards used with a task type that doesn't list them
    links = {(l.task_type_id, l.hazard_id) for l in db.scalars(select(TaskTypeHazard))}
    tnames = {t.id: t.name for t in db.scalars(select(TaskType))}
    hnames = {h.id: h.name for h in approved_hz}
    links_cand = []
    for tt, hid, n, w in db.execute(
            select(Take5.task_type_id, Take5Hazard.hazard_id, func.count(func.distinct(Take5.id)),
                   func.count(func.distinct(Take5.user_id)))
            .join(Take5Hazard, Take5Hazard.take5_id == Take5.id)
            .where(Take5.task_type_id.is_not(None), Take5Hazard.hazard_id.is_not(None))
            .group_by(Take5.task_type_id, Take5Hazard.hazard_id)):
        if (tt, hid) in links or hid not in hnames or tt not in tnames:
            continue
        if n >= min_jobs and w >= min_workers:
            links_cand.append({"task_type_id": tt, "task_type": tnames[tt], "hazard_id": hid, "hazard": hnames[hid],
                               "jobs": n, "workers": w})

    # stale: approved library items not used for a long time, while their task type was in use
    cutoff = now() - timedelta(days=30 * int(get_setting(db, "learning_stale_months")))
    used_recently = {hid for (hid,) in db.execute(
        select(Take5Hazard.hazard_id).join(Take5, Take5.id == Take5Hazard.take5_id)
        .where(Take5.received_at >= cutoff, Take5Hazard.hazard_id.is_not(None)).distinct())}
    busy_types = {tt for tt, n in db.execute(
        select(Take5.task_type_id, func.count()).where(Take5.received_at >= cutoff, Take5.task_type_id.is_not(None))
        .group_by(Take5.task_type_id)) if n >= min_jobs}
    stale = []
    for l in db.scalars(select(TaskTypeHazard).where(TaskTypeHazard.required.is_(False))):
        if l.task_type_id in busy_types and l.hazard_id not in used_recently and l.hazard_id in hnames:
            stale.append({"task_type_id": l.task_type_id, "task_type": tnames.get(l.task_type_id), "hazard_id": l.hazard_id,
                          "hazard": hnames[l.hazard_id]})

    # incidents and near misses on jobs: the hazards and controls used on those jobs' Take 5s
    since = now() - timedelta(days=365)
    flagged = defaultdict(lambda: {"incidents": set()})
    for inc in db.scalars(select(Incident).where(Incident.job_id.is_not(None), Incident.occurred_at >= since)):
        for t5 in db.scalars(select(Take5).where(Take5.job_id == inc.job_id)):
            for h in t5.hazards:
                if h.hazard_id:
                    f = flagged[("hazard", h.hazard_id)]
                    f["incidents"].add(inc.id)
                    f["name"] = h.name
                for c in h.controls:
                    if c.control_id:
                        f = flagged[("control", c.control_id)]
                        f["incidents"].add(inc.id)
                        f["name"] = c.text
    incident_flags = [{"item_type": k[0], "item_id": k[1], "name": v["name"], "incidents": sorted(v["incidents"])}
                      for k, v in flagged.items()]
    incident_flags.sort(key=lambda x: -len(x["incidents"]))
    return {"thresholds": {"jobs": min_jobs, "workers": min_workers}, "controls": controls, "hazards": hazards,
            "link_candidates": links_cand, "stale": stale, "incident_flags": incident_flags[:50],
            "measures": measures(db)}


def measures(db: DbSession, days: int = 90) -> dict:
    """Company-wide figures only: are suggestions getting better?"""
    since = now() - timedelta(days=days)
    by_source: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    for src, outcome, n in db.execute(select(SuggestionRecord.source, SuggestionRecord.outcome, func.count())
                                      .where(SuggestionRecord.at >= since)
                                      .group_by(SuggestionRecord.source, SuggestionRecord.outcome)):
        by_source[src][outcome] += n
    out_sources = {}
    for src, c in by_source.items():
        shown = c["accepted"] + c["edited"] + c["rejected"]
        out_sources[src] = {**c, "shown": shown,
                            "accepted_pct": round(100 * c["accepted"] / shown) if shown else None,
                            "edited_pct": round(100 * c["edited"] / shown) if shown else None}
    durs = [d for (d,) in db.execute(select(Take5.duration_seconds).where(Take5.received_at >= since,
                                                                          Take5.duration_seconds.is_not(None)))]
    durs = [d for d in durs if 0 < d < 3 * 3600]
    return {"days": days, "by_source": out_sources, "take5_count": len(durs),
            "take5_avg_minutes": round(sum(durs) / len(durs) / 60, 1) if durs else None}
