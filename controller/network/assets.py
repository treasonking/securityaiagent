"""Device identity and operator inventory. An address alone is never treated as proof of the same device."""
import csv
from hashlib import sha256
import io
import ipaddress
import json
import re
import time

from fastapi import HTTPException

from controller.network import parsers
from controller.network.alerts import TYPES
from controller.network.store import new_id
from offline_detection.records import SECOND, parse_object

MAX_ASSETS = 5000
# A lease explains an address first seen in another log within this many seconds.
LEASE_WINDOW = 900
FIELDS = {"name": "표시 이름", "ip": "IP 주소", "mac": "MAC 주소", "host": "호스트 이름", "type": "장비 유형",
          "group": "네트워크 그룹", "external": "자산 번호", "note": "메모", "last_seen": "마지막 관측"}
GUESS = {
    "ip": ("ip", "ipaddress", "ipaddr", "address", "leasedip", "ip주소", "내부ip"),
    "mac": ("mac", "macaddress", "macaddr", "clientid", "physicaladdress", "hardwareaddress", "mac주소"),
    "host": ("hostname", "host", "clientname", "호스트", "호스트이름"),
    "name": ("name", "devicename", "displayname", "label", "이름", "장비명", "표시이름"),
    "type": ("type", "devicetype", "category", "장비유형", "유형", "종류"),
    "group": ("group", "vlan", "scopeid", "scope", "network", "segment", "그룹", "네트워크"),
    "external": ("assetid", "assettag", "id", "serial", "자산번호"),
    "note": ("note", "notes", "comment", "description", "메모", "비고"),
    "last_seen": ("lastseen", "lastobserved", "lastactivity", "마지막관측"),
}


def internal(value):
    """Private unicast only. Broadcast, multicast and Internet peers are not local devices."""
    if not value:
        return False
    ip = ipaddress.ip_address(value)
    return (ip.is_private and not (ip.is_loopback or ip.is_multicast or ip.is_unspecified)
            and not (ip.version == 4 and (value.endswith(".255") or value.startswith("0."))))


def short(items):
    return next((item for item in items if item), None)


class Directory:
    """Resolve observations inside one write transaction. `news` collects what the alert rules compare."""

    def __init__(self, db, source, nature, *, monitored):
        self.db, self.source, self.nature, self.monitored = db, source, nature, monitored
        self.cache, self.seen, self.news = {}, {}, []
        self.full = False
        self.total = db.execute("SELECT count(*) FROM net_assets").fetchone()[0]

    def holders(self, kind, value):
        return self.db.execute("""SELECT i.asset_id, i.source, a.managed, a.last_seen, a.name FROM net_identities i
                                  JOIN net_assets a ON a.id=i.asset_id WHERE i.kind=? AND i.value=? AND i.current=1
                                  ORDER BY a.managed DESC, coalesce(a.last_seen,0) DESC, a.id""", (kind, value)).fetchall()

    def values(self, asset, kind):
        return [row[0] for row in self.db.execute(
            "SELECT value FROM net_identities WHERE asset_id=? AND kind=? AND current=1", (asset, kind))]

    def match(self, ip, mac, host, external, stamp=None):
        """(asset, basis). Two agreeing identifiers or a unique one, otherwise a provisional address match."""
        if external:
            found = self.holders("external", self.source + ":" + external)
            if found:
                return found[0][0], "external"
        if mac:
            found = self.db.execute("""SELECT asset_id FROM net_identities WHERE kind='mac' AND value=?
                                       ORDER BY current DESC, last_seen DESC""", (mac,)).fetchone()
            if found:
                return found[0], "mac"
        at = self.holders("ip", ip) if ip else []
        if host:
            for row in at:
                known = self.values(row[0], "mac")
                if host.lower() in [v.lower() for v in self.values(row[0], "host")] and not (mac and known):
                    return row[0], "ip+host"
        if mac:
            # Flow logs show only the address of a new device. Its lease, at about the same time, names the same device.
            # Records the operator touched, or that carry any other identifier, are never joined this way.
            if self.monitored and stamp is not None and len(at) == 1 and self.nameless(at[0][0], stamp):
                return at[0][0], "lease"
            return None, None
        if at:
            if self.monitored or any(row[1] == self.source for row in at):
                same = [row for row in at if row[1] == self.source]
                return (at[0] if self.monitored else same[0])[0], "ip"
            return None, None
        if host and not ip:
            named = self.holders("host", host)
            if len(named) == 1:
                return named[0][0], "host"
        return None, None

    def nameless(self, asset, stamp):
        row = self.db.execute("SELECT * FROM net_assets WHERE id=?", (asset,)).fetchone()
        first = min((v for v in (row["first_seen"], self.seen.get(asset, (None,))[0]) if v is not None), default=None)
        return (first is not None and row["origin"] == "observed" and not row["managed"] and not row["trusted"] and row["edited"] == "[]"
                and abs(stamp - first) <= LEASE_WINDOW and not self.db.execute(
                    "SELECT 1 FROM net_identities WHERE asset_id=? AND kind<>'ip'", (asset,)).fetchone())

    def create(self, name, origin, managed, stamp):
        if self.total >= MAX_ASSETS:
            self.full = True
            return None
        self.total += 1
        asset = new_id("ast")
        self.db.execute("INSERT INTO net_assets(id,name,managed,origin,created_at) VALUES (?,?,?,?,?)",
                        (asset, name, managed, origin, int(time.time())))
        return asset

    def identify(self, asset, kind, value, stamp):
        """Record one identifier. Only a newer observation may replace the current value."""
        db = self.db
        rows = db.execute("SELECT value, source, last_seen FROM net_identities WHERE asset_id=? AND kind=? AND current=1",
                          (asset, kind)).fetchall()
        family = [row for row in rows if kind != "ip" or (":" in row[0]) == (":" in value)]
        current = True
        if kind in ("ip", "host") and not (kind == "ip" and ":" in value):
            for old, source, last in family:
                if old == value or source != self.source:
                    continue
                if last > stamp:
                    current = False
                    continue
                db.execute("UPDATE net_identities SET current=0 WHERE asset_id=? AND kind=? AND value=?", (asset, kind, old))
                self.news.append(dict(type="identity_change", asset=asset, stamp=stamp, kind=kind, before=old, after=value))
        db.execute("""INSERT INTO net_identities VALUES (?,?,?,?,?,?,?) ON CONFLICT(asset_id,kind,value) DO UPDATE SET
                      first_seen=min(first_seen,excluded.first_seen), last_seen=max(last_seen,excluded.last_seen),
                      current=max(current,excluded.current)""", (asset, kind, value, self.source, stamp, stamp, current))

    def observe(self, stamp, ip=None, mac=None, host=None, *, external=None, create=True, managed=0, origin="observed",
                name=None):
        """Seconds in, (asset id, basis) out. Repeated identical observations are served from the batch cache."""
        key = (ip, mac, host, external)
        if key in self.cache:
            asset, basis = self.cache[key]
        else:
            asset, basis = self.match(ip, mac, host, external, stamp)
            known = set() if asset is None else {row[0] for row in self.db.execute(
                "SELECT kind FROM net_identities WHERE asset_id=? AND current=1", (asset,))}
            if asset is None:
                if not create:
                    return None, None
                asset = self.create(name or host or ip or mac or external, origin, managed, stamp)
                if asset is None:
                    return None, None
                basis = "new"
                self.news.append(dict(type="new_asset", asset=asset, stamp=stamp))
            if basis == "lease" and host:
                self.db.execute("UPDATE net_assets SET name=? WHERE id=? AND name=?", (host, asset, ip))
            if mac and ip:
                # Another device held this address with a different hardware address.
                for row in self.holders("ip", ip):
                    others = [] if row[0] == asset else self.values(row[0], "mac")
                    if others:
                        self.db.execute("UPDATE net_identities SET current=0 WHERE asset_id=? AND kind='ip' AND value=? "
                                        "AND last_seen<=?", (row[0], ip, stamp))
                        self.news.append(dict(type="identity_change", asset=row[0], stamp=stamp, kind="mac",
                                              before=others[0], after=mac, other=asset))
            if external:
                self.identify(asset, "external", self.source + ":" + external, stamp)
            if mac:
                self.identify(asset, "mac", mac, stamp)
            # A provisional match must not copy the other identifiers onto the asset.
            if ip and (basis != "ip" or "ip" not in known):
                self.identify(asset, "ip", ip, stamp)
            if host and basis != "ip":
                self.identify(asset, "host", host, stamp)
            if len(self.cache) > 20_000:
                self.cache.clear()
            self.cache[key] = asset, ("ip" if basis == "new" and not mac and not host else basis)
        low, high, old = self.seen.get(asset, (stamp, stamp, None))
        self.seen[asset] = min(low, stamp), max(high, stamp), basis
        if ip or mac or host:
            self.seen.setdefault((asset, ip, mac, host), stamp)
            self.seen[asset, ip, mac, host] = max(stamp, self.seen[asset, ip, mac, host])
        return asset, basis

    def flush(self):
        for key, value in self.seen.items():
            if isinstance(key, tuple):
                asset, *identifiers = key
                for kind, item in zip(("ip", "mac", "host"), identifiers):
                    if item:
                        self.db.execute("UPDATE net_identities SET last_seen=max(last_seen,?) "
                                        "WHERE asset_id=? AND kind=? AND value=?", (value, asset, kind, item))
                continue
            low, high, basis = value
            self.db.execute("""UPDATE net_assets SET first_seen=min(coalesce(first_seen,?),?),
                               basis=CASE WHEN coalesce(last_seen,0)<=? THEN ? ELSE basis END,
                               last_seen=max(coalesce(last_seen,?),?) WHERE id=?""",
                            (low, low, high, basis, high, high, key))
            self.db.execute("""INSERT INTO net_asset_sources VALUES (?,?,?,?,?) ON CONFLICT DO UPDATE SET
                               first_seen=min(first_seen,excluded.first_seen), last_seen=max(last_seen,excluded.last_seen)""",
                            (key, self.source, self.nature, low, high))
        self.seen.clear()


# --- operator files ---------------------------------------------------------

def scalar(value):
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    return str(value)


def rows_of(text, form):
    """Column names and rows of a CSV or JSON inventory."""
    text = text.removeprefix("\ufeff")
    if form == "csv":
        lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
        if not lines:
            raise ValueError("자료가 비어 있습니다")
        # Router exports often put a title above the real header.
        start = next((i for i, line in enumerate(lines[:40]) if guess(re.split(r"[,;\t]", line.replace('"', ""))).keys()
                      & {"ip", "mac"}), 0)
        mark = max(",;\t", key=lines[start].count)
        reader = csv.reader(io.StringIO("\n".join(lines[start:])), delimiter=mark, strict=True)
        try:
            header = [cell.strip() for cell in next(reader)]
            if len(set(header)) != len(header):
                raise ValueError("중복된 열 이름이 있습니다")
            return header, [dict(zip(header, cells)) for cells in reader if any(cell.strip() for cell in cells)]
        except csv.Error:
            raise ValueError("CSV 형식 오류") from None
    try:
        data = json.loads(text)
    except RecursionError:
        raise ValueError("JSON 중첩 한도 초과") from None
    except ValueError:
        data = [parse_object(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        data = short(value for value in data.values() if isinstance(value, list)) or [data]
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("JSON 객체 목록이 필요합니다")
    header = list(dict.fromkeys(key for row in data for key in row))
    return header, [{key: scalar(value) for key, value in row.items()} for row in data]


def guess(header):
    names = {re.sub(r"[\s_.-]", "", str(name)).lower(): name for name in header}
    result = {}
    for field, options in GUESS.items():
        option = short(option for option in options if option in names)
        if option:
            result[field] = names[option]
    return result


def load(text, form):
    if form in ("csv", "json"):
        header, rows = rows_of(text, form)
        if len(rows) > MAX_ASSETS:
            raise ValueError(f"한 번에 {MAX_ASSETS}행까지 가져올 수 있습니다")
        return header, rows
    # Existing firewall and Zeek records contribute observations, not inventory columns.
    state, found, errors = {"mtime": int(time.time()) * SECOND}, [], []
    for number, line in enumerate(text.removeprefix("\ufeff").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = parsers.parse(form, line, state, number)
            if event and (event.src or event.mac):
                found.append(event)
        except ValueError as exc:
            errors.append((number, str(exc)))
    return None, (found, errors)


def import_rows(db, text, form, mapping, *, label, nature, managed):
    """Apply an import in the caller's transaction. Preview runs the same code and rolls it back."""
    now = int(time.time())
    directory = Directory(db, "import:" + label, nature, monitored=False)
    header, rows = load(text, form)
    errors, touched, created = [], {}, 0
    if header is None:
        events, errors = rows
        for event in events:
            if not internal(event.src) and not event.mac:
                continue
            asset, basis = directory.observe(event.stamp // SECOND, event.src, event.mac, event.host)
            if asset:
                created += basis == "new"
                touched[asset] = event.src or event.mac
        total = len(events) + len(errors)
    else:
        total = len(rows)
        mapping = {field: column for field, column in mapping.items() if column}
        if not set(mapping.values()) <= set(header) or not mapping.keys() & {"ip", "mac", "external"}:
            raise ValueError("IP, MAC 또는 자산 번호 중 하나 이상의 열을 연결하세요")
        for number, row in enumerate(rows, 1):
            try:
                get = {field: row.get(column) for field, column in mapping.items()}
                ip, mac = parsers.address(get.get("ip")), parsers.mac(get.get("mac"))
                host, external, name = (parsers.clean(get.get(key)) for key in ("host", "external", "name"))
                kind, group, note = (parsers.clean(get.get(key)) for key in ("type", "group", "note"))
                if not (ip or mac or external):
                    raise ValueError("식별 정보가 없습니다")
                seen = parsers.micros(get["last_seen"]) // SECOND if parsers.clean(get.get("last_seen")) else None
            except ValueError as exc:
                errors.append((number, str(exc)))
                continue
            asset, basis = directory.observe(seen or now, ip, mac, host, external=external, managed=int(managed),
                                             origin="import", name=name or host)
            if not asset:
                errors.append((number, "자산 수 한도 초과"))
                continue
            created += basis == "new" and asset not in touched
            touched[asset] = ip or mac or external
            current = db.execute("SELECT * FROM net_assets WHERE id=?", (asset,)).fetchone()
            edited = json.loads(current["edited"])
            # The operator's own name, type, group and note always win over a file.
            for field, value in (("name", name), ("type", kind), ("area", group), ("note", note)):
                if value and field not in edited and not (field == "note" and current["note"]):
                    db.execute(f"UPDATE net_assets SET {field}=? WHERE id=?", (value, asset))
            if managed:
                db.execute("UPDATE net_assets SET managed=1 WHERE id=?", (asset,))
            if seen is None:
                # Listed in a file today, but no observation time was supplied.
                directory.seen.pop(asset, None)
                db.execute("INSERT INTO net_asset_sources VALUES (?,?,?,?,?) ON CONFLICT DO UPDATE SET last_seen=excluded.last_seen",
                           (asset, directory.source, nature, now, now))
    directory.flush()
    changes = [row for row in directory.news if row["type"] == "identity_change"]
    return dict(rows=total, assets=len(touched), created=created, matched=len(touched) - created,
                excluded=len(errors), changes=len(changes), errors=[dict(line=n, reason=r) for n, r in errors[:20]]), changes


def digest(text, form, mapping, managed):
    return sha256(json.dumps([text, form, sorted(mapping.items()), managed], ensure_ascii=False).encode()).hexdigest()


# --- views and operator edits ----------------------------------------------

def view(db, row):
    asset = {key: row[key] for key in ("id", "name", "type", "area", "note", "trusted", "managed", "origin",
                                       "first_seen", "last_seen", "basis", "created_at")}
    asset.update(trusted=bool(row["trusted"]), managed=bool(row["managed"]))
    asset["identities"] = [dict(kind=r[0], value=r[1].split(":", 2)[-1] if r[0] == "external" else r[1],
                                source=r[2], first_seen=r[3], last_seen=r[4], current=bool(r[5]))
                           for r in db.execute("""SELECT kind,value,source,first_seen,last_seen,current FROM net_identities
                               WHERE asset_id=? ORDER BY current DESC, kind, last_seen DESC LIMIT 60""", (row["id"],))]
    asset["ip"] = [i["value"] for i in asset["identities"] if i["kind"] == "ip" and i["current"]]
    asset["mac"] = [i["value"] for i in asset["identities"] if i["kind"] == "mac" and i["current"]]
    asset["sources"] = [dict(name=r[0], nature=r[1], first_seen=r[2], last_seen=r[3]) for r in db.execute(
        "SELECT source,nature,first_seen,last_seen FROM net_asset_sources WHERE asset_id=? ORDER BY last_seen DESC", (row["id"],))]
    return asset


def listing(db, search="", state="all", page=1, size=50):
    where, args = [], []
    if search:
        where.append("""(instr(lower(a.name),?) OR EXISTS (SELECT 1 FROM net_identities i WHERE i.asset_id=a.id
                         AND instr(lower(i.value),?)))""")
        args += [search.lower()] * 2
    where += {"managed": ["a.managed=1"], "unmanaged": ["a.managed=0"], "trusted": ["a.trusted=1"],
              # Group addresses once. Comparing every pair takes minutes on a full inventory.
              "duplicates": ["""a.id IN (SELECT asset_id FROM net_identities WHERE kind='ip' AND current=1 AND value IN
                  (SELECT value FROM net_identities WHERE kind='ip' AND current=1 GROUP BY value HAVING count(*)>1))"""]}.get(state, [])
    clause = " WHERE " + " AND ".join(where) if where else ""
    total = db.execute("SELECT count(*) FROM net_assets a" + clause, args).fetchone()[0]
    rows = db.execute("SELECT a.* FROM net_assets a" + clause +
                      " ORDER BY a.managed, coalesce(a.last_seen,0) DESC, a.id LIMIT ? OFFSET ?",
                      [*args, size, (page - 1) * size]).fetchall()
    return dict(items=[view(db, row) for row in rows], total=total, page=page, size=size, counts=counts(db))


def counts(db):
    row = db.execute("""SELECT count(*), coalesce(sum(managed),0), coalesce(sum(trusted),0),
                        coalesce(sum(last_seen IS NULL),0) FROM net_assets""").fetchone()
    return dict(total=row[0], managed=row[1], unmanaged=row[0] - row[1], trusted=row[2], never_observed=row[3])


def one(db, asset):
    row = db.execute("SELECT * FROM net_assets WHERE id=?", (asset,)).fetchone()
    if not row:
        raise HTTPException(404, "ASSET_NOT_FOUND")
    return row


def detail(db, asset):
    data = view(db, one(db, asset))
    data["events"] = [dict(row) for row in db.execute(
        """SELECT id,stamp/1000000 AS at,kind,action,src,dst,port,proto,sent,returned,file,line,source_id
           FROM net_events WHERE asset_id=? ORDER BY stamp DESC LIMIT 20""", (asset,))]
    data["alerts"] = [dict(id=r[0], type=r[1], title=TYPES[r[1]][0], status=r[2], last_at=r[3]) for r in db.execute(
        "SELECT id,type,status,last_at FROM net_alerts WHERE asset_id=? ORDER BY last_at DESC LIMIT 20", (asset,))]
    data["duplicates"] = [dict(id=r[0], name=r[1], ip=r[2]) for r in db.execute(
        """SELECT DISTINCT a.id,a.name,j.value FROM net_identities i JOIN net_identities j ON j.kind='ip'
           AND j.value=i.value AND j.asset_id<>i.asset_id AND j.current=1 JOIN net_assets a ON a.id=j.asset_id
           WHERE i.asset_id=? AND i.kind='ip' AND i.current=1 LIMIT 20""", (asset,))]
    return data


def update(db, asset, changes):
    row = one(db, asset)
    edited = set(json.loads(row["edited"]))
    for field, value in changes.items():
        db.execute(f"UPDATE net_assets SET {field}=? WHERE id=?", (value, asset))
        if field not in ("trusted", "managed"):
            edited.add(field)
    if changes.get("trusted"):
        # Confirming a device settles its own discovery alert, nothing else.
        db.execute("UPDATE net_assets SET managed=1 WHERE id=?", (asset,))
        db.execute("UPDATE net_alerts SET status='reviewed' WHERE asset_id=? AND type='new_asset' AND status='open'", (asset,))
    db.execute("UPDATE net_assets SET edited=? WHERE id=?", (json.dumps(sorted(edited)), asset))


def merge(db, source, target):
    """Operator-confirmed only. Notes and evidence from both records are kept."""
    if source == target:
        raise HTTPException(422, "SAME_ASSET")
    old, new = one(db, source), one(db, target)
    db.execute("INSERT OR IGNORE INTO net_identities SELECT ?,kind,value,source,first_seen,last_seen,current "
               "FROM net_identities WHERE asset_id=?", (target, source))
    db.execute("INSERT OR IGNORE INTO net_asset_sources SELECT ?,source,nature,first_seen,last_seen "
               "FROM net_asset_sources WHERE asset_id=?", (target, source))
    for table in ("net_events", "net_alerts"):
        db.execute(f"UPDATE {table} SET asset_id=? WHERE asset_id=?", (target, source))
    for row in db.execute("SELECT * FROM net_links WHERE src=? OR dst=?", (source, source)).fetchall():
        ends = [target if end == source else end for end in (row["src"], row["dst"])]
        db.execute("DELETE FROM net_links WHERE src=? AND dst=? AND source=?", (row["src"], row["dst"], row["source"]))
        if ends[0] != ends[1]:
            link(db, *ends, row["source"], row["nature"], row["first_seen"], row["last_seen"], row["events"], row["answered"])
    seen = [v for v in (old["first_seen"], new["first_seen"]) if v is not None]
    last = [v for v in (old["last_seen"], new["last_seen"]) if v is not None]
    note = "\n".join(dict.fromkeys(filter(None, (new["note"], old["note"]))))
    db.execute("""UPDATE net_assets SET first_seen=?, last_seen=?, note=?, managed=max(managed,?), trusted=max(trusted,?)
                  WHERE id=?""", (min(seen, default=None), max(last, default=None), note, old["managed"], old["trusted"], target))
    if "name" not in json.loads(new["edited"]) and db.execute(
            "SELECT 1 FROM net_identities WHERE asset_id=? AND kind='ip' AND value=?", (target, new["name"])).fetchone():
        # A bare address is only a placeholder name.
        db.execute("UPDATE net_assets SET name=? WHERE id=?", (old["name"], target))
    db.execute("DELETE FROM net_assets WHERE id=?", (source,))


def link(db, src, dst, source, nature, first, last, events, answered):
    db.execute("""INSERT INTO net_links VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
                  first_seen=min(first_seen,excluded.first_seen), last_seen=max(last_seen,excluded.last_seen),
                  events=events+excluded.events, answered=answered+excluded.answered""",
               (src, dst, source, nature, first, last, events, answered))
