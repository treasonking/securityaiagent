"""Authenticated operator routes for monitoring. Paths and files are chosen here, never by a model."""
import json
from pathlib import Path
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from controller.network import alerts, assets, collect, osinfo, views
from controller.network.monitor import Monitor
from controller.network.parsers import KINDS, address, clean, mac
from controller.network.store import SETTINGS, Store, new_id

IMPORT_BYTES = 5 * 1024 * 1024
AssetId = Annotated[str, PathParam(pattern=r"^ast_[0-9a-f]{16}$")]
AlertId = Annotated[str, PathParam(pattern=r"^alr_[0-9a-f]{16}$")]
SourceId = Annotated[str, PathParam(pattern=r"^src_[0-9a-f]{16}$")]
Page = Annotated[int, Query(ge=1, le=100_000)]
Nature = Literal["actual", "synthetic"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def label(value):
    text = clean(value)
    if not text:
        raise ValueError("이름을 입력하세요")
    return text


class Folder(Strict):
    folder: str = Field(min_length=1, max_length=400)
    pattern: str | None = Field(None, max_length=120)


class NewSource(Folder):
    name: str = Field(min_length=1, max_length=80)
    pattern: str = Field(min_length=1, max_length=120)
    kind: Literal["securitylab", "winfw", "auth", "zeek", "suricata", "dhcp"]
    nature: Nature
    from_start: bool = True
    silent_minutes: int = Field(60, ge=1, le=43200)
    start: bool = True


class State(Strict):
    state: Literal["running", "paused", "stopped"]


class Import(Strict):
    name: str = Field(min_length=1, max_length=80)
    format: Literal["csv", "json", "winfw", "zeek"]
    text: str = Field(min_length=1, max_length=IMPORT_BYTES)
    mapping: dict[Literal["name", "ip", "mac", "host", "type", "group", "external", "note", "last_seen"],
                  Annotated[str, Field(max_length=200)]] | None = None
    nature: Nature
    managed: bool = True
    digest: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")


class Edit(Strict):
    name: str | None = Field(None, max_length=120)
    type: str | None = Field(None, max_length=60)
    area: str | None = Field(None, max_length=60)
    note: str | None = Field(None, max_length=2000)
    trusted: bool | None = None
    managed: bool | None = None


class NewAsset(Strict):
    name: str = Field(min_length=1, max_length=120)
    ip: str | None = Field(None, max_length=60)
    mac: str | None = Field(None, max_length=40)
    type: str | None = Field(None, max_length=60)
    area: str | None = Field(None, max_length=60)
    note: str = Field("", max_length=2000)
    trusted: bool = False


class Merge(Strict):
    into: str = Field(pattern=r"^ast_[0-9a-f]{16}$")


class Review(Strict):
    status: Literal["open", "reviewed", "dismissed"] | None = None
    note: str | None = Field(None, max_length=2000)


class Settings(Strict):
    values: dict[str, int]

    @field_validator("values")
    @classmethod
    def bounded(cls, values):
        for key, value in values.items():
            if key not in SETTINGS or not SETTINGS[key][1] <= value <= SETTINGS[key][2]:
                raise ValueError("설정 범위를 확인하세요")
        return values


def note_text(value):
    """Keep line breaks of an operator note, reject other control characters."""
    lines = [line.rstrip() for line in value.replace("\r\n", "\n").split("\n")]
    if not all(line.replace("\t", " ").isprintable() for line in lines):
        raise HTTPException(422, "메모에 표시할 수 없는 문자가 있습니다")
    return "\n".join(lines).strip()


class Network:
    def __init__(self, repo, *, read=osinfo.interfaces):
        self.store = Store(repo)
        self.monitor = Monitor(self.store, read=read)


class Rollback(Exception):
    pass


def attach_network(app, network, owner, write_owner):
    router = APIRouter(prefix="/api/offline-logs/network")
    store, monitor = network.store, network.monitor

    def invalid(exc):
        return HTTPException(422, str(exc))

    @router.get("/overview")
    def overview(user: str = Depends(owner)):
        with store.read() as db:
            return views.overview(db, monitor)

    @router.get("/traffic")
    def traffic(range: Literal["5m", "30m", "1h", "24h", "custom"] = "1h",
                start: Annotated[int | None, Query(ge=0, le=2**40)] = None,
                end: Annotated[int | None, Query(ge=0, le=2**40)] = None, user: str = Depends(owner)):
        with store.read() as db:
            return views.traffic(db, monitor, range, start, end)

    @router.get("/topology")
    def topology(user: str = Depends(owner)):
        with store.read() as db:
            return views.topology(db, monitor)

    # --- assets
    @router.get("/assets")
    def list_assets(search: Annotated[str, Query(max_length=80)] = "", page: Page = 1,
                    state: Literal["all", "managed", "unmanaged", "trusted", "duplicates"] = "all", user: str = Depends(owner)):
        with store.read() as db:
            return assets.listing(db, search.strip(), state, page)

    @router.get("/assets/{asset}")
    def asset_detail(asset: AssetId, user: str = Depends(owner)):
        with store.read() as db:
            return assets.detail(db, asset)

    @router.post("/assets", status_code=201)
    def add_asset(data: NewAsset, user: str = Depends(write_owner)):
        try:
            name, ip, hardware = label(data.name), address(data.ip), mac(data.mac)
            kind, area = clean(data.type), clean(data.area)
        except ValueError as exc:
            raise invalid(exc) from None
        with store.write() as db:
            if hardware and db.execute("SELECT 1 FROM net_identities WHERE kind='mac' AND value=?", (hardware,)).fetchone():
                raise HTTPException(409, "같은 MAC 주소의 자산이 이미 있습니다")
            asset = new_id("ast")
            now = int(time.time())
            db.execute("INSERT INTO net_assets(id,name,type,area,note,trusted,managed,origin,edited,created_at) VALUES (?,?,?,?,?,?,1,'manual',?,?)",
                       (asset, name, kind, area, note_text(data.note), int(data.trusted), json.dumps(["area", "name", "note", "type"]), now))
            for key, value in (("ip", ip), ("mac", hardware)):
                if value:
                    db.execute("INSERT INTO net_identities VALUES (?,?,?,'manual',?,?,1)", (asset, key, value, now, now))
            db.execute("INSERT INTO net_asset_sources VALUES (?,'manual','actual',?,?)", (asset, now, now))
            return assets.detail(db, asset)

    @router.post("/assets/{asset}")
    def edit_asset(asset: AssetId, data: Edit, user: str = Depends(write_owner)):
        changes = data.model_dump(exclude_unset=True)
        try:
            if "name" in changes:
                changes["name"] = label(changes["name"])
            for key in ("type", "area"):
                if key in changes:
                    changes[key] = clean(changes[key])
        except ValueError as exc:
            raise invalid(exc) from None
        for key in ("trusted", "managed"):
            if changes.get(key, False) is None:
                del changes[key]
        if "note" in changes:
            changes["note"] = note_text(changes["note"] or "")
        with monitor.busy, store.write() as db:
            assets.update(db, asset, changes)
            return assets.detail(db, asset)

    @router.post("/assets/{asset}/merge")
    def merge_asset(asset: AssetId, data: Merge, user: str = Depends(write_owner)):
        with monitor.busy, store.write() as db:
            assets.merge(db, asset, data.into)
            return assets.detail(db, data.into)

    # --- imports
    async def received(request: Request):
        """Bound the body before parsing it."""
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > IMPORT_BYTES * 2:
                raise HTTPException(413, "파일 크기가 5 MiB를 초과했습니다")
        try:
            return Import.model_validate_json(bytes(data))
        except ValidationError:
            raise HTTPException(422, "가져오기 요청을 확인하세요") from None

    def apply(data, commit):
        if len(data.text.encode()) > IMPORT_BYTES:
            raise HTTPException(413, "파일 크기가 5 MiB를 초과했습니다")
        try:
            name = label(data.name)
            header = assets.load(data.text, data.format)[0]
            mapping = data.mapping if data.mapping is not None else (assets.guess(header) if header else {})
            key = assets.digest(name + "\n" + data.nature + "\n" + data.text, data.format, mapping, data.managed)
            out = dict(columns=header, mapping=mapping, digest=key, fields=assets.FIELDS, committed=False, already=False)
            if header is not None and not mapping.keys() & {"ip", "mac", "external"} and not commit:
                return dict(out, result=None, problem="IP, MAC 또는 자산 번호 열을 연결하세요")
            if commit and data.digest != key:
                raise HTTPException(409, "미리보기 이후 내용이 바뀌었습니다. 다시 확인하세요")
            with monitor.busy:
                try:
                    with store.write() as db:
                        if db.execute("SELECT 1 FROM net_imports WHERE digest=?", (key,)).fetchone():
                            return dict(out, already=True, result=None)
                        result, changes = assets.import_rows(db, data.text, data.format, mapping, label=name,
                                                             nature=data.nature, managed=data.managed and header is not None)
                        if not commit:
                            raise Rollback
                        now = int(time.time())
                        alerts.news(db, dict(id=None, name=name, nature=data.nature), changes, now)
                        db.execute("INSERT INTO net_imports VALUES (?,?,?,?,?)",
                                   (key, name, data.format, now, json.dumps(result, ensure_ascii=False)))
                except Rollback:
                    return dict(out, result=result)
            return dict(out, result=result, committed=True)
        except ValueError as exc:
            raise invalid(exc) from None

    @router.post("/import/preview")
    async def preview(request: Request, user: str = Depends(write_owner)):
        return await run_in_threadpool(apply, await received(request), False)

    @router.post("/import/commit")
    async def commit(request: Request, user: str = Depends(write_owner)):
        return await run_in_threadpool(apply, await received(request), True)

    @router.get("/imports")
    def imports(user: str = Depends(owner)):
        with store.read() as db:
            return [dict(name=r[0], format=r[1], created_at=r[2], result=json.loads(r[3])) for r in db.execute(
                "SELECT name,format,created_at,result FROM net_imports ORDER BY created_at DESC LIMIT 30")]

    # --- alerts
    @router.get("/alerts")
    def list_alerts(status: Literal["all", "open", "reviewed", "dismissed"] = "all", page: Page = 1,
                    type: Annotated[str | None, Query(max_length=40)] = None, user: str = Depends(owner)):
        if type and type not in alerts.TYPES:
            raise HTTPException(422, "INVALID_TYPE")
        with store.read() as db:
            return alerts.listing(db, status, type, None, page)

    @router.get("/alerts/{alert}")
    def get_alert(alert: AlertId, user: str = Depends(owner)):
        with store.read() as db:
            rows = alerts.listing(db, alert_id=alert)["items"]
            if not rows:
                raise HTTPException(404, "ALERT_NOT_FOUND")
            return rows[0]

    @router.post("/alerts/{alert}")
    def review(alert: AlertId, data: Review, user: str = Depends(write_owner)):
        with store.write() as db:
            if not db.execute("SELECT 1 FROM net_alerts WHERE id=?", (alert,)).fetchone():
                raise HTTPException(404, "ALERT_NOT_FOUND")
            if data.status:
                db.execute("UPDATE net_alerts SET status=? WHERE id=?", (data.status, alert))
            if data.note is not None:
                db.execute("UPDATE net_alerts SET note=? WHERE id=?", (note_text(data.note), alert))
            db.execute("""INSERT INTO net_review_history(alert_id,at,status,annotated)
                          SELECT id,?,status,note<>'' FROM net_alerts WHERE id=?""",(int(time.time()),alert))
            return alerts.view(db.execute("SELECT * FROM net_alerts WHERE id=?", (alert,)).fetchone())

    # --- monitoring sources and settings
    @router.get("/sources")
    def list_sources(user: str = Depends(owner)):
        with store.read() as db:
            settings = store.settings(db)
            return dict(items=views.sources(db, monitor), kinds=KINDS, settings=settings, health=monitor.health(),
                        limits={key: dict(default=v[0], min=v[1], max=v[2]) for key, v in SETTINGS.items()},
                        excluded=[dict(r) for r in db.execute("SELECT source_id,file,line,position,reason,at FROM net_excluded ORDER BY id DESC LIMIT 50")])

    @router.post("/folder")
    def folder(data: Folder, user: str = Depends(write_owner)):
        try:
            return collect.browse(data.folder, collect.pattern_text(data.pattern) if data.pattern else None)
        except ValueError as exc:
            raise invalid(exc) from None

    @router.post("/sources", status_code=201)
    def add_source(data: NewSource, user: str = Depends(write_owner)):
        try:
            path, pattern, name = collect.folder_path(data.folder), collect.pattern_text(data.pattern), label(data.name)
            names, total = collect.matching(path, pattern)
        except (OSError, ValueError) as exc:
            raise invalid(exc if isinstance(exc, ValueError) else "폴더를 읽을 수 없습니다") from None
        if path == Path(store.repo.path).resolve().parent:
            raise invalid("앱 데이터 폴더는 수집할 수 없습니다")
        if total > collect.MAX_FILES:
            raise invalid(f"패턴에 맞는 파일이 {collect.MAX_FILES}개를 넘습니다. 이름을 더 구체적으로 지정하세요")
        source = new_id("src")
        now = int(time.time())
        with monitor.busy:
            with store.write() as db:
                if db.execute("SELECT 1 FROM net_sources WHERE name=? OR (folder=? AND pattern=?)", (name, str(path), pattern)).fetchone():
                    raise HTTPException(409, "같은 이름 또는 같은 파일을 읽는 출처가 있습니다")
                db.execute("INSERT INTO net_sources VALUES (?,?,?,?,?,?,'stopped',?,?,?,NULL,NULL,NULL,NULL)",
                           (source, name, str(path), pattern, data.kind, data.nature, int(data.from_start), data.silent_minutes, now))
            with store.read() as db:
                row = dict(db.execute("SELECT * FROM net_sources WHERE id=?", (source,)).fetchone())
            try:
                monitor.collector.baseline(row, now)
            except (OSError, ValueError):
                with store.write() as db:
                    db.execute("DELETE FROM net_sources WHERE id=?", (source,))
                raise invalid("로그 파일을 읽을 수 없습니다. 권한을 확인하세요") from None
        return change_state(source, State(state="running"), user) if data.start else current(source)

    def current(source):
        with store.read() as db:
            return next(row for row in views.sources(db, monitor) if row["id"] == source)

    @router.post("/sources/{source}/state")
    def change_state(source: SourceId, data: State, user: str = Depends(write_owner)):
        with monitor.busy, store.write() as db:
            row = db.execute("SELECT state FROM net_sources WHERE id=?", (source,)).fetchone()
            if not row:
                raise HTTPException(404, "SOURCE_NOT_FOUND")
            if row["state"] != data.state:
                db.execute("UPDATE net_sources SET state=?, error=NULL, started_at=CASE WHEN ?='running' THEN ? ELSE started_at END WHERE id=?",
                           (data.state, data.state, int(time.time()), source))
        if data.state == "running":
            monitor.wake.set()
        return current(source)

    @router.post("/sources/{source}/delete")
    def delete_source(source: SourceId, user: str = Depends(write_owner)):
        with monitor.busy, store.write() as db:
            if not db.execute("DELETE FROM net_sources WHERE id=?", (source,)).rowcount:
                raise HTTPException(404, "SOURCE_NOT_FOUND")
        monitor.pending.pop(source, None)
        return dict(deleted=True)

    @router.post("/settings")
    def save_settings(data: Settings, user: str = Depends(write_owner)):
        store.save_settings(data.values)
        with store.read() as db:
            return store.settings(db)

    from controller.network import cases
    cases.attach(router, store, owner, write_owner)
    from controller.network import exports
    exports.attach(router, network, owner, write_owner)
    app.include_router(router)
