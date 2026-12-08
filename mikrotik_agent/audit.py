"""Ringkasan konfigurasi router + pemeriksaan keamanan (HANYA MEMBACA lewat user ai-monitor).

python -m mikrotik_agent --audit   → menulis laporan_konfigurasi.txt dan menampilkannya.
Password tidak pernah ikut: API RouterOS memang tidak mengirim password, dan nama user PPPoE disamarkan.
"""
from __future__ import annotations
import re

from . import routeros
from .checks import _fmt_rate


def _get(api, *path) -> list[dict] | None:
    try:
        return [dict(r) for r in api.path(*path)]
    except Exception:
        return None  # menu tidak ada di versi/model ini, atau tidak ada izin


def _b(v) -> bool:
    return routeros._bool(v)


def _mask(s) -> str:
    s = str(s or "")
    return s[:3] + "***" if len(s) > 3 else "***"


def _rate(v) -> str:
    m = re.fullmatch(r"\s*(\d+)\s*", str(v or "0"))
    return _fmt_rate(float(m.group(1))) if m else str(v)


def _limit(v) -> str:
    up, _, down = str(v or "0/0").partition("/")
    return f"up {_rate(up)} / down {_rate(down)}"


def _rule(r: dict) -> str:
    keys = ("chain", "action", "protocol", "src-address", "dst-address", "dst-port", "in-interface",
            "in-interface-list", "out-interface", "out-interface-list", "connection-state", "src-address-list",
            "dst-address-list", "to-addresses", "to-ports", "new-packet-mark", "new-connection-mark")
    parts = [f"{k}={r[k]}" for k in keys if r.get(k) not in (None, "")]
    flag = " [NONAKTIF]" if _b(r.get("disabled")) else ""
    cmt = f"  ;; {r['comment']}" if r.get("comment") else ""
    return " ".join(parts) + flag + cmt


def build_report(api) -> tuple[str, list[str]]:
    """Kembalikan (teks laporan, daftar temuan keamanan)."""
    out: list[str] = []
    risks: list[str] = []

    def sec(title):
        out.extend(["", "=" * 70, title, "=" * 70])

    ident = (_get(api, "system", "identity") or [{}])[0].get("name")
    res = (_get(api, "system", "resource") or [{}])[0]
    rb = (_get(api, "system", "routerboard") or [{}])[0]
    clock = (_get(api, "system", "clock") or [{}])[0]
    sec("1. SISTEM")
    out += [f"Nama router   : {ident}",
            f"Model         : {res.get('board-name')} ({rb.get('model', '-')}), arsitektur {res.get('architecture-name')}",
            f"RouterOS      : {res.get('version')}   firmware: {rb.get('current-firmware', '-')}",
            f"Uptime        : {res.get('uptime')}   CPU: {res.get('cpu-load')}% ({res.get('cpu-count')} core)",
            f"Zona waktu    : {clock.get('time-zone-name', '-')}"]
    ver = str(res.get("version") or "")
    m = re.match(r"(\d+)\.(\d+)", ver)
    if m and (int(m.group(1)) < 7 or (int(m.group(1)) == 7 and int(m.group(2)) < 12)):
        risks.append(f"🟠 RouterOS {ver} sudah lama. Perbarui ke versi stable terbaru (System > Packages > Check For Updates).")

    sec("2. INTERFACE")
    for i in _get(api, "interface") or []:
        st = "UP" if _b(i.get("running")) else ("NONAKTIF" if _b(i.get("disabled")) else "down")
        out.append(f"{str(i.get('name')):<22} {str(i.get('type')):<10} {st:<9} {i.get('comment') or ''}")
    for title, path, fields in (("Bridge", ("interface", "bridge"), ("name", "vlan-filtering", "protocol-mode")),
                                ("Port bridge", ("interface", "bridge", "port"), ("bridge", "interface", "pvid")),
                                ("VLAN", ("interface", "vlan"), ("name", "vlan-id", "interface")),
                                ("Interface list", ("interface", "list", "member"), ("list", "interface"))):
        rows = _get(api, *path)
        if rows:
            out.append(f"-- {title}:")
            out += ["   " + "  ".join(f"{f}={r.get(f)}" for f in fields if r.get(f) is not None) for r in rows]
    pppoe = _get(api, "interface", "pppoe-client")
    if pppoe:
        out.append("-- PPPoE client (koneksi ISP):")
        out += [f"   {p.get('name')} di {p.get('interface')} user={_mask(p.get('user'))} "
                f"{'NONAKTIF' if _b(p.get('disabled')) else ''}" for p in pppoe]
    wifi = _get(api, "interface", "wifi") or _get(api, "interface", "wireless")
    if wifi:
        out.append("-- WiFi:")
        for w in wifi:
            ssid = w.get("configuration.ssid") or w.get("ssid")
            out.append(f"   {w.get('name')} SSID={ssid} {'NONAKTIF' if _b(w.get('disabled')) else ''}")

    sec("3. ALAMAT IP & ROUTING")
    for a in _get(api, "ip", "address") or []:
        out.append(f"{str(a.get('address')):<20} di {a.get('interface')}"
                   + (" (dinamis)" if _b(a.get("dynamic")) else "") + (" [NONAKTIF]" if _b(a.get("disabled")) else ""))
    dhcpc = _get(api, "ip", "dhcp-client")
    if dhcpc:
        out += [f"DHCP client di {d.get('interface')}: {d.get('status')} {d.get('address') or ''}" for d in dhcpc]
    out.append("-- Route:")
    for r in _get(api, "ip", "route") or []:
        if _b(r.get("dynamic")) and r.get("dst-address") != "0.0.0.0/0":
            continue
        st = "aktif" if _b(r.get("active")) else "tidak aktif"
        out.append(f"   {str(r.get('dst-address')):<18} via {r.get('gateway')} distance={r.get('distance')} {st}"
                   + (f" check-gateway={r['check-gateway']}" if r.get("check-gateway") else "")
                   + (f"  ;; {r['comment']}" if r.get("comment") else ""))
    defaults = [r for r in _get(api, "ip", "route") or [] if r.get("dst-address") == "0.0.0.0/0" and not _b(r.get("disabled"))]
    if len(defaults) < 2:
        risks.append("🟡 Hanya 1 jalur internet (default route). Belum ada ISP cadangan/failover.")
    elif not any(r.get("check-gateway") for r in defaults):
        risks.append("🟡 Ada lebih dari 1 default route tapi tanpa check-gateway. Failover bisa tidak jalan saat ISP putus di luar modem.")

    sec("4. DHCP & DNS")
    for d in _get(api, "ip", "dhcp-server") or []:
        out.append(f"DHCP server {d.get('name')} di {d.get('interface')} pool={d.get('address-pool')} "
                   f"lease={d.get('lease-time')}" + (" [NONAKTIF]" if _b(d.get("disabled")) else ""))
    for n in _get(api, "ip", "dhcp-server", "network") or []:
        out.append(f"   jaringan {n.get('address')} gateway={n.get('gateway')} dns={n.get('dns-server')}")
    for p in _get(api, "ip", "pool") or []:
        out.append(f"   pool {p.get('name')}: {p.get('ranges')}")
    leases = _get(api, "ip", "dhcp-server", "lease") or []
    static = [x for x in leases if not _b(x.get("dynamic"))]
    out.append(f"Lease: {len(leases)} total, {sum(1 for x in leases if x.get('status') == 'bound')} terhubung, "
               f"{len(static)} statis")
    dns = (_get(api, "ip", "dns") or [{}])[0]
    out.append(f"DNS: server={dns.get('servers') or '-'} dinamis={dns.get('dynamic-servers') or '-'} "
               f"allow-remote-requests={dns.get('allow-remote-requests')}")

    sec("5. FIREWALL")
    filt = _get(api, "ip", "firewall", "filter") or []
    nat = _get(api, "ip", "firewall", "nat") or []
    mangle = _get(api, "ip", "firewall", "mangle") or []
    raw = _get(api, "ip", "firewall", "raw") or []
    lists = _get(api, "ip", "firewall", "address-list") or []
    for title, rows in (("Filter", filt), ("NAT", nat), ("Mangle", mangle), ("Raw", raw)):
        out.append(f"-- {title} ({len(rows)} aturan):")
        out += [f"   {i:>2}. {_rule(r)}" for i, r in enumerate(rows) if not _b(r.get("dynamic"))]
    if lists:
        names: dict[str, int] = {}
        for x in lists:
            names[str(x.get("list"))] = names.get(str(x.get("list")), 0) + 1
        out.append("-- Address list: " + ", ".join(f"{k} ({v})" for k, v in names.items()))
    active = [r for r in filt if not _b(r.get("disabled"))]
    inp_drop = [r for r in active if r.get("chain") == "input" and r.get("action") in ("drop", "reject")]
    if not inp_drop:
        risks.append("🔴 Tidak ada aturan DROP di chain INPUT. Router bisa diakses dari internet "
                     "(Winbox/SSH/DNS terbuka). Ini risiko paling besar.")
    if not any(r.get("chain") == "forward" and r.get("action") == "drop" for r in active):
        risks.append("🟠 Tidak ada aturan DROP di chain FORWARD (koneksi dari internet ke LAN tidak disaring).")
    if str(dns.get("allow-remote-requests")).lower() in ("true", "yes") and not inp_drop:
        risks.append("🔴 DNS menerima permintaan dari luar tanpa firewall input. Router bisa dipakai untuk serangan DNS.")
    if any(r.get("action") == "fasttrack-connection" for r in active):
        out.append("Catatan: FastTrack AKTIF (koneksi cepat melewati queue/batas bandwidth).")
    if not any(r.get("action") in ("masquerade", "src-nat") for r in nat):
        risks.append("🟡 Tidak ada aturan masquerade/src-nat. Cek apakah NAT dibuat di tempat lain.")

    sec("6. BATAS BANDWIDTH (QUEUE)")
    sq = _get(api, "queue", "simple") or []
    qt = _get(api, "queue", "tree") or []
    qtypes = [q for q in _get(api, "queue", "type") or [] if q.get("kind") == "pcq"]
    out.append(f"Simple queue: {len(sq)}   Queue tree: {len(qt)}   Tipe PCQ: {len(qtypes)}")
    out += [f"   {q.get('name')}: {q.get('target')} {_limit(q.get('max-limit'))}"
            + (" [NONAKTIF]" if _b(q.get("disabled")) else "") for q in sq[:40]]
    out += [f"   tree {q.get('name')} parent={q.get('parent')} max-limit={_rate(q.get('max-limit'))} "
            f"priority={q.get('priority')}" for q in qt[:40]]
    if not sq and not qt:
        risks.append("🟡 Belum ada pembagian bandwidth (queue/PCQ). Satu orang download besar bisa membuat semua lemot.")

    sec("7. LAYANAN & AKSES ROUTER")
    for s in _get(api, "ip", "service") or []:
        on = not _b(s.get("disabled"))
        out.append(f"{str(s.get('name')):<9} port {str(s.get('port')):<6} {'AKTIF' if on else 'mati':<6} "
                   f"dari: {s.get('address') or 'MANA SAJA'}")
        if on and s.get("name") in ("telnet", "ftp", "www"):
            risks.append(f"🟠 Layanan {s.get('name')} aktif (tidak terenkripsi). Matikan bila tidak dipakai.")
        if on and s.get("name") in ("winbox", "ssh", "api", "api-ssl", "www-ssl") and not s.get("address"):
            risks.append(f"🟡 {s.get('name')} bisa diakses dari alamat mana saja. Batasi 'Available From' ke jaringan LAN.")
    users = _get(api, "user") or []
    out.append("-- User:")
    out += [f"   {str(u.get('name')):<14} grup={str(u.get('group')):<12} dari={u.get('address') or 'mana saja'}"
            f"{' [NONAKTIF]' if _b(u.get('disabled')) else ''}" for u in users]
    if any(u.get("name") == "admin" and not _b(u.get("disabled")) for u in users):
        risks.append("🟠 User bawaan 'admin' masih aktif. Buat user admin baru dengan nama lain, lalu nonaktifkan 'admin'.")
    full_any = [u.get("name") for u in users if u.get("group") == "full" and not u.get("address") and not _b(u.get("disabled"))]
    if full_any:
        risks.append(f"🟡 User full-akses tanpa batasan alamat: {', '.join(full_any)}.")
    extras = (("Bandwidth server", ("tool", "bandwidth-server"), "enabled", True),
              ("SOCKS proxy", ("ip", "socks"), "enabled", True),
              ("Web proxy", ("ip", "proxy"), "enabled", True),
              ("UPnP", ("ip", "upnp"), "enabled", True),
              ("SNMP", ("snmp",), "enabled", True),
              ("IP Cloud/DDNS", ("ip", "cloud"), "ddns-enabled", False),
              ("MAC Winbox", ("tool", "mac-server", "mac-winbox"), "allowed-interface-list", False),
              ("Neighbor discovery", ("ip", "neighbor", "discovery-settings"), "discover-interface-list", False))
    for title, path, key, risky in extras:
        row = (_get(api, *path) or [None])[0]
        if row is None:
            continue
        val = row.get(key)
        out.append(f"{title:<20}: {key}={val}")
        if risky and _b(val):
            risks.append(f"🟠 {title} aktif. Matikan bila tidak dipakai (sering disalahgunakan dari internet).")
        if title in ("MAC Winbox", "Neighbor discovery") and str(val).lower() == "all":
            risks.append(f"🟡 {title} aktif di SEMUA interface (termasuk arah internet). Batasi ke LAN.")
    snmp = (_get(api, "snmp", "community") or [])
    if any(c.get("name") == "public" and not _b(c.get("disabled")) for c in snmp) and \
            _b(((_get(api, "snmp") or [{}])[0]).get("enabled")):
        risks.append("🟠 SNMP memakai community 'public'. Ganti nama community-nya.")

    sec("8. OTOMATISASI & PEMANTAUAN")
    for s in _get(api, "system", "scheduler") or []:
        out.append(f"Scheduler {s.get('name')}: tiap {s.get('interval')} jalankan {str(s.get('on-event'))[:80]}")
    for s in _get(api, "system", "script") or []:
        out.append(f"Script {s.get('name')} (terakhir jalan {s.get('last-started', '-')})")
    for n in _get(api, "tool", "netwatch") or []:
        out.append(f"Netwatch {n.get('host')} {n.get('status')} {n.get('comment') or ''}")
    log_act = _get(api, "system", "logging", "action") or []
    if not any(a.get("target") in ("disk", "remote") for a in log_act):
        risks.append("🟡 Log router hanya di memori (hilang saat restart). Pertimbangkan log ke disk/remote.")

    head = [f"LAPORAN KONFIGURASI ROUTER {ident}",
            "Dibuat oleh agent MikroTik (hanya membaca). Password tidak ditampilkan.", "",
            f"TEMUAN KEAMANAN & KESEHATAN: {len(risks)}"]
    head += risks or ["✅ Tidak ada temuan penting."]
    return "\n".join(head + out) + "\n", risks
