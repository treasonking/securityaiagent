"""Read-only projections. Local interface counters and observed network records are never added together."""
import ipaddress
import time

from fastapi import HTTPException

from controller.network import assets
from controller.network.alerts import TYPES
from offline_detection.records import SECOND

RANGES = {"5m": 300, "30m": 1800, "1h": 3600, "24h": 86400}
MAX_SPAN = 31 * 86400
STEPS = (60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400)
MAX_NODES = 200


def span(name, start=None, end=None, now=None):
    now = int(now or time.time())
    if name in RANGES:
        return now - RANGES[name], now
    if name != "custom" or start is None or end is None or not 0 < end - start <= MAX_SPAN or start < 0:
        raise HTTPException(422, "INVALID_RANGE")
    return start, end


def step(length):
    return next(s for s in STEPS if length / s <= 60)


def sources(db, monitor=None, now=None):
    now = int(now or time.time())
    result = []
    for row in db.execute("""SELECT s.*, (SELECT count(*) FROM net_events e WHERE e.source_id=s.id) AS events,
            (SELECT coalesce(sum(excluded),0) FROM net_ingest i WHERE i.source_id=s.id) AS excluded,
            (SELECT coalesce(sum(duplicates),0) FROM net_ingest i WHERE i.source_id=s.id) AS duplicates
            FROM net_sources s ORDER BY s.created_at"""):
        item = {key: row[key] for key in row.keys()}
        base = max(row["last_data_at"] or 0, row["started_at"] or row["created_at"], int(monitor.started) if monitor else 0)
        item["silent"] = row["state"] == "running" and now - base >= row["silent_minutes"] * 60
        item["pending"] = (monitor.pending.get(row["id"]) if monitor else None) or None
        item["files"] = [dict(name=f[0], size=f[1], offset=f[2], line=f[3], rotated=bool(f[4])) for f in db.execute(
            "SELECT name,size,offset,line,rotated_at FROM net_files WHERE source_id=? AND gone=0 ORDER BY id DESC LIMIT 20", (row["id"],))]
        result.append(item)
    return result


def local_series(db, monitor, start, end, size):
    """Bytes per second of the gateway interfaces. Missing buckets stay missing."""
    points = [(p[0], p[1], p[2]) for p in monitor.traffic.snapshot()["points"] if start <= p[0] <= end]
    if end - start <= 1800 and points:
        return dict(step=monitor.interval, points=[dict(t=int(t), rx=rx, tx=tx) for t, rx, tx in points])
    rows = db.execute("""SELECT minute/?*? AS at, sum(rx), sum(tx), sum(seconds) FROM net_traffic
                         WHERE main=1 AND minute>=? AND minute<? GROUP BY at ORDER BY at""", (size, size, start // 60 * 60, end))
    return dict(step=size, points=[dict(t=r[0], rx=r[1] / r[3], tx=r[2] / r[3]) for r in rows if r[3]])


def traffic(db, monitor, name, start=None, end=None, now=None):
    start, end = span(name, start, end, now)
    size = step(end - start)
    local = local_series(db, monitor, start, end, size)
    local["volume"] = [dict(t=r[0], rx=r[1], tx=r[2]) for r in db.execute(
        "SELECT minute/?*? AS at, sum(rx), sum(tx) FROM net_traffic WHERE main=1 AND minute>=? AND minute<? GROUP BY at ORDER BY at",
        (size, size, start // 60 * 60, end))]
    low, high = start * SECOND, end * SECOND
    observed = [dict(t=r[0], sent=r[1], returned=r[2], events=r[3], devices=r[4], measured=r[5]) for r in db.execute(
        """SELECT stamp/1000000/?*? AS at, coalesce(sum(sent),0), coalesce(sum(returned),0), count(*),
                  count(DISTINCT asset_id), count(sent) FROM net_events WHERE stamp>=? AND stamp<? GROUP BY at ORDER BY at""",
        (size, size, low, high))]
    protocols = [dict(name=(r[0] or "").upper(), events=r[1]) for r in db.execute(
        "SELECT lower(proto), count(*) AS n FROM net_events WHERE stamp>=? AND stamp<? AND proto IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1",
        (low, high))]
    if len(protocols) > 5:
        protocols = [*protocols[:4], dict(name="기타", events=sum(p["events"] for p in protocols[4:]))]
    ingest = [dict(t=r[0], accepted=r[1], excluded=r[2], duplicates=r[3]) for r in db.execute(
        """SELECT minute/?*? AS at, sum(accepted), sum(excluded), sum(duplicates) FROM net_ingest
           WHERE minute>=? AND minute<? GROUP BY at ORDER BY at""", (size, size, start // 60 * 60, end))]
    alerts = [dict(t=r[0], count=r[1]) for r in db.execute(
        "SELECT first_at/?*? AS at, count(*) FROM net_alerts WHERE first_at>=? AND first_at<? GROUP BY at ORDER BY at",
        (size, size, start, end))]
    natures = [r[0] for r in db.execute("""SELECT DISTINCT s.nature FROM net_sources s WHERE EXISTS (
        SELECT 1 FROM net_events e WHERE e.source_id=s.id AND e.stamp>=? AND e.stamp<?)""", (low, high))]
    return dict(start=start, end=end, step=size, local=local, observed=observed, protocols=protocols, ingest=ingest,
                alerts=alerts, natures=sorted(natures))


def device(rows):
    """This PC's inventory identifiers, from the interface that has a default gateway."""
    main = [row for row in rows if row.get("main")] or [row for row in rows if row["status"] == "up"]
    return main[0] if main else None


def overview(db, monitor, now=None):
    now = int(now or time.time())
    local = monitor.traffic.snapshot()
    local.pop("points")
    day = now - 86400
    recent = db.execute("SELECT count(*), sum(status='open') FROM net_alerts WHERE last_at>=?", (day,)).fetchone()
    seen = db.execute("SELECT count(*) FROM net_assets WHERE last_seen>=?", (now - 3600,)).fetchone()[0]
    fresh = db.execute("SELECT count(*) FROM net_alerts WHERE type='new_asset' AND status='open'").fetchone()[0]
    return dict(local=local, assets=dict(assets.counts(db), seen_hour=seen, new_open=fresh),
                alerts=dict(day=recent[0], open=db.execute("SELECT count(*) FROM net_alerts WHERE status='open'").fetchone()[0]),
                sources=[{k: s[k] for k in ("id", "name", "state", "kind", "nature", "silent", "error", "last_data_at")}
                         for s in sources(db, monitor, now)], health=monitor.health(), now=now)


def topology(db, monitor):
    """Nodes are inventory rows. Edges exist only where a stored record or this PC's own settings show one."""
    total = db.execute("SELECT count(*) FROM net_assets").fetchone()[0]
    rows = db.execute("""SELECT a.*, (SELECT count(*) FROM net_alerts n WHERE n.asset_id=a.id AND n.status='open') AS alerts,
                         EXISTS (SELECT 1 FROM net_alerts n WHERE n.asset_id=a.id AND n.type='new_asset' AND n.status='open') AS fresh
                         FROM net_assets a ORDER BY alerts DESC, a.managed DESC, coalesce(a.last_seen,0) DESC LIMIT ?""", (MAX_NODES,)).fetchall()
    interfaces = monitor.traffic.snapshot()["interfaces"]
    own = device(interfaces)
    networks = [ipaddress.ip_network(net) for row in interfaces if row["status"] == "up" for net in row["networks"]]
    nodes, by_ip, by_mac = [], {}, {}
    for row in rows:
        item = assets.view(db, row)
        group = item["area"]
        basis = "자산 자료" if group else None
        if not group and item["ip"]:
            # Only this PC's own prefixes are known. No subnet size is assumed for anything else.
            found = next((str(net) for net in networks for ip in item["ip"] if ipaddress.ip_address(ip) in net), None)
            group, basis = found, "이 PC의 네트워크 설정" if found else None
        nodes.append(dict(id=item["id"], name=item["name"], kind="asset", type=item["type"], managed=item["managed"],
                          trusted=item["trusted"], ip=item["ip"][:3], first_seen=item["first_seen"], last_seen=item["last_seen"],
                          group=group, group_basis=basis, alerts=row["alerts"], fresh=bool(row["fresh"]),
                          sources=[dict(name=s["name"], nature=s["nature"]) for s in item["sources"][:4]]))
        by_ip.update({ip: item["id"] for ip in item["ip"]})
        by_mac.update({value: item["id"] for value in item["mac"]})
    shown = {node["id"] for node in nodes}
    edges = [dict(src=r["src"], dst=r["dst"], source=r["source"], nature=r["nature"], first_seen=r["first_seen"],
                  last_seen=r["last_seen"], events=r["events"], answered=r["answered"], basis="관측 기록")
             for r in db.execute("SELECT * FROM net_links ORDER BY last_seen DESC LIMIT 1000")
             if all(end in shown or end == "external" for end in (r["src"], r["dst"]))]
    if any("external" in (e["src"], e["dst"]) for e in edges):
        nodes.append(dict(id="external", name="외부 네트워크 (집계)", kind="external", group=None, alerts=0, fresh=False,
                          managed=False, trusted=False, ip=[], sources=[], first_seen=None, last_seen=None, type=None, group_basis=None))
    if own:
        network = own["networks"][0] if own["networks"] else None
        local = by_mac.get(own["mac"])
        base = dict(kind="local", managed=True, trusted=True, group=network, group_basis="이 PC의 네트워크 설정", alerts=0,
                    fresh=False, first_seen=None, last_seen=None, sources=[dict(name="운영체제", nature="actual")])
        if local:
            next(node for node in nodes if node["id"] == local)["kind"] = "local"
        else:
            local = "local"
            nodes.append(dict(base, id=local, name="이 PC", type=own["name"], ip=own["ipv4"]))
        for gateway in own["gateways"][:2]:
            end = by_ip.get(gateway)
            if not end:
                end = "gateway:" + gateway
                nodes.append(dict(base, id=end, kind="gateway", name="기본 게이트웨이", type=None, ip=[gateway], managed=False, trusted=False))
            if end != local:
                edges.append(dict(src=local, dst=end, source="운영체제", nature="actual", first_seen=None, last_seen=None, events=0,
                                  answered=0, basis="이 PC의 기본 게이트웨이 설정"))
    return dict(nodes=nodes, edges=edges, total=total, limit=MAX_NODES)


# --- facts for the analyst. No addresses, names, accounts, paths or IDs. ----

def size_text(value):
    for unit in ("바이트", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:,.0f}{unit}" if unit == "바이트" else f"{value:,.1f}{unit}"
        value /= 1000


def window_totals(db, start, end):
    """Rates keep partly measured periods comparable."""
    local = db.execute("SELECT coalesce(sum(rx),0), coalesce(sum(tx),0), count(DISTINCT minute) FROM net_traffic "
                       "WHERE main=1 AND minute>=? AND minute<?", (start, end)).fetchone()
    seen = db.execute("SELECT count(*), coalesce(sum(sent),0), count(sent), count(DISTINCT asset_id), coalesce(sum(action='deny'),0) "
                      "FROM net_events WHERE stamp>=? AND stamp<?", (start * SECOND, end * SECOND)).fetchone()
    alerts = db.execute("SELECT count(*) FROM net_alerts WHERE first_at>=? AND first_at<?", (start, end)).fetchone()[0]
    return dict(rx=local[0], tx=local[1], minutes=local[2], events=seen[0], sent=seen[1], measured=seen[2],
                devices=seen[3], denied=seen[4], alerts=alerts)


def alert_counts(db, since, column="last_at"):
    return [(TYPES[row[0]][0], row[1]) for row in db.execute(
        f"SELECT type, count(*) AS n FROM net_alerts WHERE {column}>=? GROUP BY type ORDER BY n DESC, type", (since,))]
