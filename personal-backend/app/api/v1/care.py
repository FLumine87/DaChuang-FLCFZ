"""Owner-only personal agent controls. All dates on the wire are Unix seconds."""

import os
import time
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ...services import care, care_push, steward, steward_store as db
from .steward import current, get_account, expire_prompts

router = APIRouter(prefix="/steward", tags=["personal-care"])


def owner(c, a, write=False):
    uid = a["user_id"]
    if write:
        db.lock_account(c, uid)
    if not care.enabled() or not db.enabled(get_account(c, uid)):
        raise HTTPException(409, "请先开启个人心理管家")
    return uid


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    active: bool = False
    name: str = Field("", max_length=30)
    mode: Literal["auto", "listen", "act", "think", "casual"] = "auto"
    voice: Literal["温和", "直接", "轻松"] = "温和"
    length: Literal["简短", "适中", "详细"] = "适中"
    zone: str = Field("Asia/Shanghai", max_length=80)
    quiet_start: int = Field(22, ge=0, le=23)
    quiet_end: int = Field(8, ge=0, le=23)
    daily: int = Field(1, ge=1, le=3)
    weekly: int = Field(3, ge=1, le=10)
    pause: float = Field(0, ge=0, le=4102444800)
    pause_all: bool = False
    weekly_report: bool = False
    monthly_report: bool = False
    reviews: bool = False
    report_hour: int = Field(19, ge=0, le=23)
    muted: list[str] = Field(default_factory=list, max_length=50)
    blocked: list[str] = Field(default_factory=list, max_length=50)
    focus: str = Field("", max_length=60)
    goal: str = Field("", max_length=100)
    goal_date: str = Field("", max_length=10)
    version: int = 0


def save_preferences(c, uid, changes):
    old = care.preferences(c, uid)
    if changes.pop("version", old["version"]) != old["version"]:
        raise HTTPException(409, "设置已更新，请刷新后再试")
    p = {**old, **changes}
    try:
        ZoneInfo(p["zone"])
        if p["goal"]:
            date.fromisoformat(p["goal_date"])
    except (ValueError, ZoneInfoNotFoundError):
        raise HTTPException(422, "请检查时区和目标日期")
    if any(len(t) > 100 for t in p["muted"] + p["blocked"]):
        raise HTTPException(422, "话题过长")
    since = p.pop("since") or time.time()
    if p["active"] and not old["active"]:
        since = time.time()
    version = p.pop("version") + 1
    db.execute(
        c,
        """INSERT INTO care_preferences(user_id,settings,version,since)
        VALUES (:u,:s,:v,:since) ON CONFLICT(user_id) DO UPDATE SET
        settings=excluded.settings,version=excluded.version,since=excluded.since,next_check=0""",
        dict(u=uid, s=db.dump(p), v=version, since=since),
    )
    if any(
        p[k] != old[k]
        for k in ("goal", "goal_date", "focus", "voice", "length", "name", "mode", "blocked", "muted")
    ):
        db.execute(
            c, "UPDATE steward_accounts SET snapshot='{}',fingerprint='' WHERE user_id=:u", dict(u=uid)
        )
        db.execute(c, "DELETE FROM steward_suggestions WHERE user_id=:u AND state='suggested'", dict(u=uid))
        db.execute(c, "DELETE FROM care_recaps WHERE user_id=:u", dict(u=uid))
        db.dirty(uid, c)
    db.execute(
        c,
        "INSERT INTO steward_imports(user_id,kind) VALUES (:u,'care-managed') ON CONFLICT DO NOTHING",
        dict(u=uid),
    )
    expire_prompts(c, uid)
    if p["zone"] != old["zone"]:
        db.execute(c, "DELETE FROM care_recaps WHERE user_id=:u", dict(u=uid))
    if p["goal"] != old["goal"] or p["focus"] != old["focus"] or p["goal_date"] != old["goal_date"]:
        db.execute(
            c,
            "DELETE FROM care_tasks WHERE user_id=:u AND kind='care' AND topic IN ('目标回顾',:f)",
            dict(u=uid, f=old["focus"]),
        )
    db.execute(
        c,
        """DELETE FROM care_tasks WHERE user_id=:u AND kind IN ('care','feedback') AND
      (:off OR topic IN (SELECT value FROM json_each(:muted)) OR (kind='feedback' AND :skip)
       OR (topic='每周回顾' AND :no_week) OR (topic='每月回顾' AND :no_month))""",
        dict(
            u=uid,
            off=not p["active"],
            muted=db.dump(p["muted"]),
            skip=not p["reviews"],
            no_week=not p["weekly_report"],
            no_month=not p["monthly_report"],
        ),
    )
    return care.preferences(c, uid)


@router.patch("/preferences")
def preferences(body: Preferences, a=Depends(current)):
    with db.transaction() as c:
        uid = owner(c, a, True)
        return save_preferences(c, uid, body.model_dump(exclude_unset=True))


def public(task):
    return {
        key: task[key]
        for key in (
            "id",
            "kind",
            "topic",
            "title",
            "thread_id",
            "plan_id",
            "due",
            "expires",
            "status",
            "version",
            "sent",
            "opened",
            "seen",
        )
    } | {"refs": db.load(task["refs"], [])}


@router.get("/care")
def inbox(a=Depends(current)):
    now = time.time()
    with db.transaction() as c:
        uid = owner(c, a)
        p = care.preferences(c, uid)
        tasks = db.rows(
            c,
            """SELECT * FROM care_tasks WHERE user_id=:u AND status IN ('scheduled','delivered')
             AND expires>:now ORDER BY sent DESC,due LIMIT 100""",
            dict(u=uid, now=now),
        )
        visible = [
            public(t)
            for t in tasks
            if t["status"] == "delivered"
            and t["due"] <= now
            and not (p["pause"] > now and (p["pause_all"] or t["kind"] not in care.EXPLICIT))
        ]
        questions = db.load(get_account(c, uid)["snapshot"]).get("questions", [])
        for message in visible:
            if message["kind"] != "care":
                continue
            for question in questions:
                if question["text"] == message["title"] and care.question_ok(question, message["refs"], p["muted"]):
                    message["drafts"] = care.reply_drafts(question.get("drafts"))
                    break
        pending = [
            public(t) for t in tasks if t["kind"] in care.EXPLICIT and (not t["sent"] or t["due"] > now)
        ]
        return dict(
            preferences=p,
            messages=visible,
            followups=pending,
            push_key=care_push.public_key(),
            preview=os.getenv("STEWARD_CARE") == "preview",
        )


class Appointment(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,90}$")
    title: str = Field(min_length=1, max_length=160)
    due: float = Field(gt=0, lt=4102444800)
    expires: float = Field(gt=0, lt=4102444800)
    thread_id: str | None = None
    source: str = Field("", max_length=120)
    plan_id: int | None = None
    override_quiet: bool = False


def validate_time(p, due, expires, override):
    if not time.time() < due < expires:
        raise HTTPException(422, "提醒时间应在未来，且早于失效时间")
    if care.quiet(p, care.local(due, p).hour) and not override:
        raise HTTPException(409, "提醒时间处于免打扰时段，请改期或确认本次例外")


@router.post("/followups")
def create(body: Appointment, a=Depends(current)):
    if body.plan_id is not None and (body.plan_id <= 0 or body.source):
        raise HTTPException(422, "请选择一个有效的关联计划")
    if body.source or body.plan_id:
        with db.transaction() as c:
            uid = owner(c, a)
            if body.plan_id and not db.enabled(get_account(c, uid), "feedback"):
                raise HTTPException(409, "请先授权使用行动反馈")
        try:
            steward.reconcile(uid)
            if body.plan_id:
                fresh = steward.bridge(uid=uid, sources="feedback", timeout=4)
                if str(fresh["user_id"]) != uid or fresh["username"] != a["username"]:
                    raise ValueError("计划归属不一致")
                pending = {r["id"] for r in fresh["plans"] if r["status"] == "pending"}
        except Exception:
            raise HTTPException(503, "暂时无法核对原记录，请重试")
    with db.transaction() as c:
        uid = owner(c, a, True)
        p = care.preferences(c, uid)
        if not p["version"]:
            p = save_preferences(c, uid, {})
        params = dict(u=uid, t=body.thread_id, s=body.source, p=body.plan_id)
        if body.thread_id and not db.enabled(get_account(c, uid), "chat"):
            raise HTTPException(409, "请先授权使用聊天记录")
        if body.thread_id and not db.one(
            c, "SELECT 1 FROM steward_chat_threads WHERE user_id=:u AND id=:t AND deleted_at IS NULL", params
        ):
            raise HTTPException(404, "对话已失效")
        refs = []
        if body.source:
            e = db.one(
                c,
                """SELECT id FROM steward_evidence WHERE user_id=:u AND source='screening'
                   AND (source_key=:s OR 'record:'||json_extract(payload,'$.record')=:s)""",
                params,
            )
            if not e:
                raise HTTPException(409, "请检查筛查授权及记录是否已同步")
            refs = [e["id"]]
        if body.plan_id and not db.enabled(get_account(c, uid), "feedback"):
            raise HTTPException(409, "请先授权使用行动反馈")
        if body.plan_id and body.plan_id not in pending:
            raise HTTPException(409, "计划已完成或失效")
        if body.plan_id and not db.one(
            c,
            "SELECT 1 FROM steward_suggestions WHERE user_id=:u AND plan_id=:p AND state='accepted'",
            params,
        ):
            raise HTTPException(404, "计划已失效")
        kind = "screening" if refs else "plan" if body.plan_id else "appointment"
        key = "user:" + body.request_id
        if not db.one(c, "SELECT 1 FROM care_tasks WHERE user_id=:u AND request_id=:k", dict(u=uid, k=key)):
            validate_time(p, body.due, body.expires, body.override_quiet)
        row, ok = care.schedule(
            c,
            uid,
            key,
            kind,
            "本人约定",
            body.title,
            body.due,
            body.expires,
            refs,
            body.thread_id,
            body.plan_id,
        )
        if not ok:
            raise HTTPException(409, "请求内容已发生变化")
        db.execute(c, "UPDATE care_preferences SET next_check=0 WHERE user_id=:u", params)
        return public(row)


class Action(BaseModel):
    action: Literal["read", "seen", "dismiss", "snooze", "mute_topic", "cancel", "reschedule", "complete"]
    version: int
    due: float = Field(0, ge=0, lt=4102444800)
    expires: float = Field(0, ge=0, lt=4102444800)
    override_quiet: bool = False


@router.post("/messages/{mid}/actions")
@router.patch("/followups/{mid}")
def modify(mid: str, body: Action, a=Depends(current)):
    now = time.time()
    with db.transaction() as c:
        uid = owner(c, a, True)
        args = dict(id=mid, u=uid, now=now)
        t = db.one(c, "SELECT * FROM care_tasks WHERE id=:id AND user_id=:u AND expires>:now", args)
        if not t:
            raise HTTPException(404, "消息已失效")
        if t["version"] != body.version or t["status"] not in ("scheduled", "delivered"):
            raise HTTPException(409, "该事项已更新")
        action = body.action
        p = care.preferences(c, uid)
        if action in ("read", "seen"):
            field = "opened" if action == "read" else "seen"
            db.execute(
                c,
                f"UPDATE care_tasks SET {field}=COALESCE({field},:now) WHERE id=:id AND status='delivered'",
                args,
            )
        elif action == "mute_topic":
            if t["kind"] in care.EXPLICIT or len(p["muted"]) >= 50:
                raise HTTPException(422, "无法关闭此话题，请在设置中管理提醒")
            save_preferences(c, uid, dict(muted=list(set(p["muted"] + [t["topic"]]))))
        elif action in ("reschedule", "snooze"):
            if (
                action == "snooze"
                and t["status"] != "delivered"
                or action == "reschedule"
                and t["kind"] not in care.EXPLICIT
            ):
                raise HTTPException(409, "当前状态无法改期")
            expires = t["expires"] if action == "snooze" else body.expires
            validate_time(p, body.due, expires, body.override_quiet)
            db.execute(
                c,
                """UPDATE care_tasks SET due=:due,expires=:expires,status='scheduled',opened=NULL,
                 push_state='pending',version=version+1 WHERE id=:id""",
                dict(**args, due=body.due, expires=expires),
            )
        else:
            db.execute(
                c,
                "UPDATE care_tasks SET status=:state,version=version+1 WHERE id=:id",
                dict(**args, state=action),
            )
        return {"saved": True}


@router.get("/recaps")
def recaps(a=Depends(current)):
    with db.transaction() as c:
        uid = owner(c, a)
        p = care.preferences(c, uid)
        now = time.time()
        cutoff = datetime.fromtimestamp(now - 8 * 86400, ZoneInfo("UTC")).isoformat()
        evidence = db.rows(
            c,
            """SELECT * FROM steward_evidence WHERE user_id=:u
               AND (occurred_at>=:cutoff OR source='feedback') ORDER BY occurred_at DESC,id""",
            dict(u=uid, cutoff=cutoff),
        )
        events = [e for e in care.observations(evidence, ZoneInfo(p["zone"])) if e["at"] <= now]
        snapshot = db.load(get_account(c, uid)["snapshot"])
        recent = care.recent_report(events, care.local(now, p).date(), snapshot)
        return dict(
            reports=[recent] if recent else [],
            resources=care.resources(p, events),
        )


class Subscription(BaseModel):
    endpoint: str = Field(max_length=4096)
    keys: dict[str, str] = Field(default_factory=dict)


@router.post("/push/subscriptions")
def subscribe(body: Subscription, a=Depends(current)):
    if (
        not care_push.public_key()
        or not care_push.valid_endpoint(body.endpoint)
        or set(body.keys) != {"auth", "p256dh"}
    ):
        raise HTTPException(422, "浏览器订阅无效或服务器未配置推送")
    with db.transaction() as c:
        uid = owner(c, a, True)
        db.execute(
            c,
            "INSERT OR REPLACE INTO care_devices VALUES (:e,:u,:s)",
            dict(e=body.endpoint, u=uid, s=db.dump(body.model_dump())),
        )
    return {"saved": True}


@router.delete("/push/subscriptions")
def unsubscribe(body: Subscription, a=Depends(current)):
    with db.transaction() as c:
        db.execute(
            c,
            "DELETE FROM care_devices WHERE user_id=:u AND endpoint=:e",
            dict(u=a["user_id"], e=body.endpoint),
        )
    return {"saved": True}
