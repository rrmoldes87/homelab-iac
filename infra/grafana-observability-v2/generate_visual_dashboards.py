#!/usr/bin/env python3
"""Generate modern, visual, validated Grafana dashboards for the Homelab (Prometheus UID: homelab-prometheus)."""
import json
import pathlib

DS_PROM = {"type": "prometheus", "uid": "homelab-prometheus"}

MAP_UP_DOWN = [
    {"type": "value", "options": {
        "0": {"text": "DOWN", "color": "red", "index": 0},
        "1": {"text": "UP", "color": "green", "index": 1},
    }}
]

MAP_OK_FAIL = [
    {"type": "value", "options": {
        "0": {"text": "FAIL", "color": "red", "index": 0},
        "1": {"text": "OK", "color": "green", "index": 1},
    }}
]

MAP_HEALTHY = [
    {"type": "value", "options": {
        "0": {"text": "DEGRADED", "color": "red", "index": 0},
        "1": {"text": "HEALTHY", "color": "green", "index": 1},
    }}
]

TH_PCT = {"mode": "absolute", "steps": [
    {"color": "green", "value": None},
    {"color": "yellow", "value": 70},
    {"color": "red", "value": 85},
]}

TH_PCT_SOFT = {"mode": "absolute", "steps": [
    {"color": "green", "value": None},
    {"color": "yellow", "value": 75},
    {"color": "red", "value": 90},
]}

TH_UP = {"mode": "absolute", "steps": [
    {"color": "red", "value": None},
    {"color": "green", "value": 1},
]}

TH_ZERO_GOOD = {"mode": "absolute", "steps": [
    {"color": "green", "value": None},
    {"color": "red", "value": 1},
]}

TH_TLS_DAYS = {"mode": "absolute", "steps": [
    {"color": "red", "value": None},
    {"color": "orange", "value": 14},
    {"color": "yellow", "value": 30},
    {"color": "green", "value": 45},
]}

def make_target(expr, legend="", ref="A", instant=False):
    t = {"datasource": DS_PROM, "expr": expr, "refId": ref}
    if legend:
        t["legendFormat"] = legend
    if instant:
        t["instant"] = True
    return t

def p_row(pid, title, y):
    return {
        "id": pid,
        "type": "row",
        "title": title,
        "collapsed": False,
        "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
    }

def p_stat(pid, title, expr, x, y, w, h, unit="short", thresholds=None, mappings=None,
           color_mode="background_solid", graph_mode="area", legend="", decimals=None,
           instant=False, text_mode="auto", orientation="auto", reduce_values=False):
    defaults = {"unit": unit, "thresholds": thresholds or {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}}
    if mappings:
        defaults["mappings"] = mappings
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "id": pid,
        "type": "stat",
        "title": title,
        "datasource": DS_PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [make_target(expr, legend=legend, instant=instant)],
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "colorMode": color_mode,
            "graphMode": graph_mode,
            "justifyMode": "auto",
            "orientation": orientation,
            "textMode": text_mode,
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": reduce_values},
            "wideLayout": True,
        },
    }

def p_gauge(pid, title, expr, x, y, w, h, unit="percent", mn=0, mx=100, thresholds=None, legend="", instant=True):
    return {
        "id": pid,
        "type": "gauge",
        "title": title,
        "datasource": DS_PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [make_target(expr, legend=legend, instant=instant)],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "min": mn,
                "max": mx,
                "thresholds": thresholds or TH_PCT,
            },
            "overrides": [],
        },
        "options": {
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showThresholdLabels": False,
            "showThresholdMarkers": True,
            "sizing": "auto",
        },
    }

def p_bargauge(pid, title, targets, x, y, w, h, unit="short", mn=0, mx=None, thresholds=None,
               display_mode="gradient", orientation="horizontal", decimals=None):
    defaults = {
        "unit": unit,
        "min": mn,
        "thresholds": thresholds or {"mode": "absolute", "steps": [
            {"color": "green", "value": None},
            {"color": "yellow", "value": 70},
            {"color": "red", "value": 85},
        ]},
    }
    if mx is not None:
        defaults["max"] = mx
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "id": pid,
        "type": "bargauge",
        "title": title,
        "datasource": DS_PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "displayMode": display_mode,
            "orientation": orientation,
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showUnfilled": True,
            "valueMode": "color",
            "namePlacement": "auto",
        },
    }

def p_pie(pid, title, targets, x, y, w, h, unit="short", pie_type="donut", legend_pos="right"):
    return {
        "id": pid,
        "type": "piechart",
        "title": title,
        "datasource": DS_PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "color": {"mode": "palette-classic"},
            },
            "overrides": [],
        },
        "options": {
            "pieType": pie_type,
            "displayLabels": ["percent"],
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "legend": {"displayMode": "table", "placement": legend_pos, "values": ["value", "percent"]},
            "tooltip": {"mode": "single", "sort": "desc"},
        },
    }

def p_ts(pid, title, targets, x, y, w, h, unit="short", fill=22, stack="none",
         draw="line", legend_mode="table", calcs=None, mn=None, mx=None, overrides=None):
    defaults = {
        "unit": unit,
        "color": {"mode": "palette-classic"},
        "custom": {
            "drawStyle": draw,
            "lineInterpolation": "smooth",
            "lineWidth": 2,
            "fillOpacity": fill,
            "gradientMode": "opacity",
            "spanNulls": True,
            "showPoints": "never",
            "stacking": {"mode": stack, "group": "A"},
        },
    }
    if mn is not None:
        defaults["min"] = mn
    if mx is not None:
        defaults["max"] = mx
    return {
        "id": pid,
        "type": "timeseries",
        "title": title,
        "datasource": DS_PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
        "options": {
            "legend": {
                "displayMode": legend_mode,
                "placement": "bottom",
                "calcs": calcs or ["lastNotNull", "mean", "max"],
            },
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
    }

def wrap_dashboard(uid, title, tags, panels, time_from="now-6h", refresh="30s"):
    return {
        "uid": uid,
        "title": title,
        "tags": tags,
        "timezone": "browser",
        "schemaVersion": 40,
        "version": 2,
        "refresh": refresh,
        "editable": False,
        "graphTooltip": 1,
        "time": {"from": time_from, "to": "now"},
        "panels": panels,
    }


def build_noc():
    panels = [
        p_row(1, "Estado Ejecutivo del Homelab", 0),
        p_stat(2, "Alertas Activas", 'sum(ALERTS{alertstate="firing"}) or vector(0)', 0, 1, 4, 4,
               thresholds=TH_ZERO_GOOD, graph_mode="none", decimals=0),
        p_stat(3, "Targets Prometheus UP", 'sum(up)', 4, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "yellow", "value": 30}, {"color": "green", "value": 36}]},
               graph_mode="area", decimals=0),
        p_stat(4, "Nodos Proxmox UP", 'count(max by (id) (pve_up{id=~"node/.*"}) == 1)', 8, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 2}, {"color": "green", "value": 3}]},
               graph_mode="none", decimals=0),
        p_stat(5, "Traefik HA Nodos", 'sum(up{job=~"traefik-.*"})', 12, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 1}, {"color": "green", "value": 2}]},
               graph_mode="none", decimals=0),
        p_stat(6, "Probes HTTPS OK", 'sum(probe_success{job="blackbox-http"})', 16, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 16}, {"color": "green", "value": 18}]},
               graph_mode="none", decimals=0),
        p_stat(7, "Min. Días TLS", 'min((probe_ssl_earliest_cert_expiry{job="blackbox-http"} - time()) / 86400)', 20, 1, 4, 4,
               unit="d", thresholds=TH_TLS_DAYS, graph_mode="none", decimals=0),

        p_row(8, "Capacidad Global: CPU, RAM y Almacenamiento", 5),
        p_gauge(9, "CPU Media Clúster", 'avg(100 - 100 * avg by (node) (rate(node_cpu_seconds_total{mode="idle"}[5m])))', 0, 6, 4, 7,
                unit="percent", thresholds=TH_PCT, instant=False),
        p_gauge(10, "RAM Media Hosts", 'avg(100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes))', 4, 6, 4, 7,
                unit="percent", thresholds=TH_PCT),
        p_bargauge(11, "Uso de RAM por Host (%)", [
            make_target('100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)', '{{node}}', 'A', instant=True)
        ], 8, 6, 8, 7, unit="percent", mn=0, mx=100, thresholds=TH_PCT, display_mode="gradient"),
        p_bargauge(12, "Almacenamiento Clave (%)", [
            make_target('homelab_zfs_capacity_percent', 'ZFS {{pool}} (urano)', 'A', instant=True),
            make_target('homelab_truenas_pool_usage_percent', 'TrueNAS Pool', 'B', instant=True),
            make_target('100 * homelab_pbs_datastore_bytes{kind="used"} / ignoring(kind) homelab_pbs_datastore_bytes{kind="total"}', 'PBS {{datastore}}', 'C', instant=True),
            make_target('homelab_thin_usage_percent{kind="data"}', 'Thin {{node}}', 'D', instant=True),
        ], 16, 6, 8, 7, unit="percent", mn=0, mx=100, thresholds=TH_PCT_SOFT, display_mode="gradient"),

        p_row(13, "Mapa de Salud de Servicios y Tráfico", 13),
        p_stat(14, "Sondas HTTPS Críticas (18 Endpoints)", 'probe_success{job="blackbox-http"}', 0, 14, 15, 8,
               thresholds=TH_UP, mappings=MAP_UP_DOWN, color_mode="background_solid", graph_mode="none",
               legend="{{instance}}", instant=True, text_mode="value_and_name"),
        p_pie(15, "Tráfico Traefik HA por Código HTTP", [
            make_target('sum by (code) (increase(traefik_entrypoint_requests_total{job=~"traefik-.*"}[$__range]))', 'HTTP {{code}}', 'A', instant=True)
        ], 15, 14, 9, 8, unit="short"),

        p_row(16, "Rendimiento, Logs y Top Contenedores", 22),
        p_ts(17, "Tráfico Traefik HA (req/s por código)", [
            make_target('sum by (code) (rate(traefik_entrypoint_requests_total{job=~"traefik-.*"}[5m]))', 'HTTP {{code}}', 'A')
        ], 0, 23, 12, 8, unit="reqps", fill=30, stack="normal"),
        p_bargauge(18, "Top 8 Contenedores VM103 por RAM", [
            make_target('topk(8, container_memory_working_set_bytes{job="cadvisor-vm103",name!=""})', '{{name}}', 'A', instant=True)
        ], 12, 23, 12, 8, unit="bytes", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None},
            {"color": "yellow", "value": 1073741824},
            {"color": "red", "value": 2147483648},
        ]}, display_mode="gradient"),
        p_ts(19, "Latencia Sondas HTTPS (s)", [
            make_target('probe_duration_seconds{job="blackbox-http"}', '{{instance}}', 'A')
        ], 0, 31, 14, 8, unit="s", fill=12),
        p_ts(20, "Ingesta VictoriaLogs (eventos/s)", [
            make_target('sum(rate(vl_rows_ingested_total{job="victorialogs"}[5m]))', 'eventos/s', 'A')
        ], 14, 31, 10, 8, unit="ops", fill=30),
    ]
    return wrap_dashboard("homelab-noc-executive-iac", "Homelab · NOC Vista Global",
                          ["homelab", "noc", "overview", "iac"], panels)


def build_opnsense():
    panels = [
        p_row(1, "Estado del Firewall y Gateway Perimetral", 0),
        p_stat(2, "OPNsense Telegraf", 'up{job="opnsense-telegraf"}', 0, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_UP_DOWN, graph_mode="none"),
        p_stat(3, "Uptime", 'system_uptime{job="opnsense-telegraf"}', 4, 1, 5, 4,
               unit="s", thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]},
               graph_mode="none", decimals=1),
        p_stat(4, "Temperatura CPU", 'homelab_ha_infrastructure_sensor{sensor="sensor.opnsense_temp_zone_0"}', 9, 1, 5, 4,
               unit="celsius", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 60}, {"color": "red", "value": 75}
               ]}, graph_mode="area", decimals=1),
        p_stat(5, "Load Average (1m)", 'system_load1{job="opnsense-telegraf"}', 14, 1, 5, 4,
               thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 2}, {"color": "red", "value": 4}
               ]}, graph_mode="area", decimals=2),
        p_stat(6, "Drops / Errores Red (5m)",
               'sum(rate(net_drop_in{job="opnsense-telegraf"}[5m]) + rate(net_drop_out{job="opnsense-telegraf"}[5m]) + rate(net_err_in{job="opnsense-telegraf"}[5m]) + rate(net_err_out{job="opnsense-telegraf"}[5m]))',
               19, 1, 5, 4, unit="pps", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "orange", "value": 0.5}, {"color": "red", "value": 5}
               ]}, graph_mode="area", decimals=2),

        p_row(7, "Recursos de Sistema (Relojes y Memoria FreeBSD)", 5),
        p_gauge(8, "CPU Activa (%)", '100 - avg(cpu_usage_idle{job="opnsense-telegraf",cpu="cpu-total"})', 0, 6, 5, 7,
                unit="percent", thresholds=TH_PCT, instant=False),
        p_gauge(9, "RAM Usada (%)", 'mem_used_percent{job="opnsense-telegraf"}', 5, 6, 5, 7,
                unit="percent", thresholds=TH_PCT),
        p_gauge(10, "Disco Raíz / (%)", 'max(disk_used_percent{job="opnsense-telegraf",path="/"})', 10, 6, 5, 7,
                unit="percent", thresholds=TH_PCT_SOFT),
        p_pie(11, "Desglose de Memoria FreeBSD", [
            make_target('mem_active{job="opnsense-telegraf"}', 'Active', 'A', instant=True),
            make_target('mem_wired{job="opnsense-telegraf"}', 'Wired (Kernel/ZFS)', 'B', instant=True),
            make_target('mem_inactive{job="opnsense-telegraf"}', 'Inactive', 'C', instant=True),
            make_target('mem_free{job="opnsense-telegraf"}', 'Free', 'D', instant=True),
        ], 15, 6, 9, 7, unit="bytes"),

        p_row(12, "Tráfico de Red WAN, VPN y LAN", 13),
        p_bargauge(13, "Ancho de Banda Actual por Interfaz (RX + TX)", [
            make_target('(rate(net_bytes_recv{job="opnsense-telegraf"}[5m]) + rate(net_bytes_sent{job="opnsense-telegraf"}[5m])) * 8', '{{interface}}', 'A', instant=True)
        ], 0, 14, 9, 8, unit="bps", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "yellow", "value": 200000000}, {"color": "red", "value": 700000000}
        ]}, display_mode="gradient"),
        p_ts(14, "Tráfico WAN (pppoe0) y WireGuard (wg0) — RX / TX", [
            make_target('rate(net_bytes_recv{job="opnsense-telegraf",interface=~"pppoe0|wg0"}[5m]) * 8', 'RX {{interface}}', 'A'),
            make_target('rate(net_bytes_sent{job="opnsense-telegraf",interface=~"pppoe0|wg0"}[5m]) * 8', 'TX {{interface}}', 'B'),
        ], 9, 14, 15, 8, unit="bps", fill=25),

        p_row(15, "Detalle CPU, Carga y Tráfico LAN", 22),
        p_ts(16, "CPU Breakdown (User / System / IRQ)", [
            make_target('cpu_usage_user{job="opnsense-telegraf",cpu="cpu-total"}', 'User', 'A'),
            make_target('cpu_usage_system{job="opnsense-telegraf",cpu="cpu-total"}', 'System', 'B'),
            make_target('cpu_usage_irq{job="opnsense-telegraf",cpu="cpu-total"}', 'IRQ', 'C'),
        ], 0, 23, 12, 8, unit="percent", fill=35, stack="normal", mn=0, mx=100),
        p_ts(17, "Tráfico Interfaces LAN / VLAN (bps)", [
            make_target('rate(net_bytes_recv{job="opnsense-telegraf",interface=~"igc.*|vlan.*"}[5m]) * 8', 'RX {{interface}}', 'A'),
            make_target('rate(net_bytes_sent{job="opnsense-telegraf",interface=~"igc.*|vlan.*"}[5m]) * 8', 'TX {{interface}}', 'B'),
        ], 12, 23, 12, 8, unit="bps", fill=18),
        p_ts(18, "Load Average (1m / 5m / 15m)", [
            make_target('system_load1{job="opnsense-telegraf"}', 'Load 1m', 'A'),
            make_target('system_load5{job="opnsense-telegraf"}', 'Load 5m', 'B'),
            make_target('system_load15{job="opnsense-telegraf"}', 'Load 15m', 'C'),
        ], 0, 31, 12, 7, unit="short", fill=15),
        p_ts(19, "Drops y Errores de Paquetes por Interfaz", [
            make_target('rate(net_drop_in{job="opnsense-telegraf"}[5m])', 'Drop IN {{interface}}', 'A'),
            make_target('rate(net_drop_out{job="opnsense-telegraf"}[5m])', 'Drop OUT {{interface}}', 'B'),
            make_target('rate(net_err_in{job="opnsense-telegraf"}[5m]) + rate(net_err_out{job="opnsense-telegraf"}[5m])', 'Err {{interface}}', 'C'),
        ], 12, 31, 12, 7, unit="pps", fill=20),
    ]
    return wrap_dashboard("homelab-opnsense-telegraf-iac", "Homelab · OPNsense Firewall",
                          ["homelab", "opnsense", "firewall", "telegraf", "iac"], panels)


def build_traefik():
    panels = [
        p_row(1, "Estado Traefik HA (CT 148 MASTER + CT 152 BACKUP)", 0),
        p_stat(2, "CT 148 MASTER", 'up{job="traefik-ct148"}', 0, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_UP_DOWN, graph_mode="none"),
        p_stat(3, "CT 152 BACKUP", 'up{job="traefik-ct152"}', 4, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_UP_DOWN, graph_mode="none"),
        p_stat(4, "Conexiones Abiertas", 'sum(traefik_open_connections{job="traefik-ct148"})', 8, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 250}, {"color": "red", "value": 600}
               ]}, graph_mode="area", decimals=0),
        p_stat(5, "Errores HTTP 5xx (5m)", 'sum(rate(traefik_entrypoint_requests_total{job="traefik-ct148",code=~"5.."}[5m])) or vector(0)', 12, 1, 4, 4,
               unit="reqps", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "orange", "value": 0.05}, {"color": "red", "value": 0.5}
               ]}, graph_mode="area", decimals=2),
        p_stat(6, "Min. Días TLS", 'min((traefik_tls_certs_not_after{job="traefik-ct148"} - time()) / 86400)', 16, 1, 4, 4,
               unit="d", thresholds=TH_TLS_DAYS, graph_mode="none", decimals=0),
        p_stat(7, "Go Heap / Goroutines", 'go_memstats_alloc_bytes{job="traefik-ct148"}', 20, 1, 4, 4,
               unit="bytes", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 134217728}, {"color": "red", "value": 201326592}
               ]}, graph_mode="area"),

        p_row(8, "Tráfico por Servicio, Códigos HTTP y Certificados TLS", 5),
        p_pie(9, "Distribución por Código HTTP", [
            make_target('sum by (code) (increase(traefik_entrypoint_requests_total{job="traefik-ct148"}[$__range]))', 'HTTP {{code}}', 'A', instant=True)
        ], 0, 6, 7, 8, unit="short"),
        p_bargauge(10, "Top 10 Servicios por Peticiones/s", [
            make_target('topk(10, sum by (exported_service) (rate(traefik_service_requests_total{job="traefik-ct148"}[5m])))', '{{exported_service}}', 'A', instant=True)
        ], 7, 6, 10, 8, unit="reqps", thresholds={"mode": "absolute", "steps": [
            {"color": "blue", "value": None}, {"color": "green", "value": 0.5}, {"color": "yellow", "value": 10}, {"color": "red", "value": 30}
        ]}, display_mode="gradient", decimals=2),
        p_bargauge(11, "Certificados TLS — Días Restantes", [
            make_target('min by (cn, sans) ((traefik_tls_certs_not_after{job="traefik-ct148"} - time()) / 86400)', '{{cn}} ({{sans}})', 'A', instant=True)
        ], 17, 6, 7, 8, unit="d", mn=0, mx=90, thresholds=TH_TLS_DAYS, display_mode="lcd", decimals=0),

        p_row(12, "Latencias, Throughput y Errores", 14),
        p_ts(13, "Peticiones/s por EntryPoint y Código", [
            make_target('sum by (entrypoint, code) (rate(traefik_entrypoint_requests_total{job="traefik-ct148"}[5m]))', '{{entrypoint}} · {{code}}', 'A')
        ], 0, 15, 12, 8, unit="reqps", fill=28, stack="normal"),
        p_ts(14, "Latencia p50 / p95 / p99 (websecure)", [
            make_target('histogram_quantile(0.50, sum by (le) (rate(traefik_entrypoint_request_duration_seconds_bucket{job="traefik-ct148",entrypoint="websecure"}[5m])))', 'p50', 'A'),
            make_target('histogram_quantile(0.95, sum by (le) (rate(traefik_entrypoint_request_duration_seconds_bucket{job="traefik-ct148",entrypoint="websecure"}[5m])))', 'p95', 'B'),
            make_target('histogram_quantile(0.99, sum by (le) (rate(traefik_entrypoint_request_duration_seconds_bucket{job="traefik-ct148",entrypoint="websecure"}[5m])))', 'p99', 'C'),
        ], 12, 15, 12, 8, unit="s", fill=15),
        p_ts(15, "Ancho de Banda Traefik (Request vs Response)", [
            make_target('sum(rate(traefik_entrypoint_requests_bytes_total{job="traefik-ct148"}[5m]))', 'Inbound Req B/s', 'A'),
            make_target('sum(rate(traefik_entrypoint_responses_bytes_total{job="traefik-ct148"}[5m]))', 'Outbound Resp B/s', 'B'),
        ], 0, 23, 12, 7, unit="Bps", fill=25),
        p_ts(16, "Errores 4xx / 5xx por Servicio", [
            make_target('sum by (exported_service, code) (rate(traefik_service_requests_total{job="traefik-ct148",code=~"[45].."}[5m])) > 0', '{{exported_service}} ({{code}})', 'A')
        ], 12, 23, 12, 7, unit="reqps", fill=30, draw="bars"),
    ]
    return wrap_dashboard("homelab-traefik-ha-iac", "Homelab · Traefik HA Ingress",
                          ["homelab", "traefik", "ingress", "ha", "iac"], panels)


def build_pve():
    panels = [
        p_row(1, "Resumen del Clúster Proxmox VE (universe)", 0),
        p_stat(2, "Nodos PVE UP", 'count(max by (id) (pve_up{id=~"node/.*"}) == 1)', 0, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 2}, {"color": "green", "value": 3}]},
               graph_mode="none", decimals=0),
        p_stat(3, "VMs / LXCs Running", 'count(max by (id) (pve_up{id=~"(qemu|lxc)/.*"}) == 1)', 4, 1, 5, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]},
               graph_mode="area", decimals=0),
        p_stat(4, "CPU Media Clúster", 'avg(avg by (id) (pve_cpu_usage_ratio{id=~"node/.*"})) * 100', 9, 1, 5, 4,
               unit="percent", thresholds=TH_PCT, graph_mode="area", decimals=1),
        p_stat(5, "RAM Usada Clúster", 'sum(max by (id) (pve_memory_usage_bytes{id=~"node/.*"}))', 14, 1, 5, 4,
               unit="bytes", thresholds={"mode": "absolute", "steps": [{"color": "purple", "value": None}]},
               graph_mode="area"),
        p_stat(6, "RAM Total Clúster", 'sum(max by (id) (pve_memory_size_bytes{id=~"node/.*"}))', 19, 1, 5, 4,
               unit="bytes", thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]},
               graph_mode="none"),

        p_row(7, "Relojes por Nodo y Almacenamiento", 5),
        p_gauge(8, "CPU % por Nodo", 'avg by (id) (pve_cpu_usage_ratio{id=~"node/.*"}) * 100', 0, 6, 8, 7,
                unit="percent", thresholds=TH_PCT, legend="{{id}}", instant=True),
        p_gauge(9, "RAM % por Nodo", '(max by (id) (pve_memory_usage_bytes{id=~"node/.*"}) / max by (id) (pve_memory_size_bytes{id=~"node/.*"})) * 100', 8, 6, 8, 7,
                unit="percent", thresholds=TH_PCT, legend="{{id}}", instant=True),
        p_bargauge(10, "Uso de Almacenamiento PVE (%)", [
            make_target('(max by (id) (pve_disk_usage_bytes{id=~"storage/.*"}) / max by (id) (pve_disk_size_bytes{id=~"storage/.*"})) * 100', '{{id}}', 'A', instant=True)
        ], 16, 6, 8, 7, unit="percent", mn=0, mx=100, thresholds=TH_PCT_SOFT, display_mode="gradient"),

        p_row(11, "Top Invitados (VMs y Contenedores LXC)", 13),
        p_bargauge(12, "Top 12 Invitados por RAM", [
            make_target('topk(12, max by (id) (pve_memory_usage_bytes{id=~"(qemu|lxc)/.*"}) * on(id) group_left(name) max by (id, name) (pve_guest_info))', '{{name}} ({{id}})', 'A', instant=True)
        ], 0, 14, 12, 9, unit="bytes", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "yellow", "value": 4294967296}, {"color": "red", "value": 10737418240}
        ]}, display_mode="gradient"),
        p_bargauge(13, "Top 12 Invitados por CPU (%)", [
            make_target('topk(12, avg by (id) (pve_cpu_usage_ratio{id=~"(qemu|lxc)/.*"}) * 100 * on(id) group_left(name) max by (id, name) (pve_guest_info))', '{{name}} ({{id}})', 'A', instant=True)
        ], 12, 14, 12, 9, unit="percent", mn=0, mx=100, thresholds=TH_PCT, display_mode="gradient"),

        p_row(14, "Evolución Histórica y Uptime", 23),
        p_ts(15, "CPU por Nodo PVE (%)", [
            make_target('avg by (id) (pve_cpu_usage_ratio{id=~"node/.*"}) * 100', '{{id}}', 'A')
        ], 0, 24, 10, 7, unit="percent", fill=25, mn=0, mx=100),
        p_ts(16, "RAM Usada por Nodo PVE (%)", [
            make_target('(max by (id) (pve_memory_usage_bytes{id=~"node/.*"}) / max by (id) (pve_memory_size_bytes{id=~"node/.*"})) * 100', '{{id}}', 'A')
        ], 10, 24, 10, 7, unit="percent", fill=25, mn=0, mx=100),
        p_stat(17, "Uptime Hosts", 'node_time_seconds{job="node"} - node_boot_time_seconds{job="node"}', 20, 24, 4, 7,
               unit="s", thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}]},
               graph_mode="none", legend="{{node}}", instant=True, text_mode="value_and_name", orientation="horizontal"),
    ]
    return wrap_dashboard("homelab-pve-cluster-iac", "Homelab · Proxmox VE Cluster",
                          ["homelab", "proxmox", "pve", "iac"], panels)


def build_docker():
    panels = [
        p_row(1, "Resumen Docker VM103 y Salud de Aplicaciones", 0),
        p_stat(2, "Contenedores Activos", 'count(container_last_seen{job="cadvisor-vm103",name!=""})', 0, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]}, graph_mode="area", decimals=0),
        p_stat(3, "RAM Total Contenedores", 'sum(container_memory_working_set_bytes{job="cadvisor-vm103",name!=""})', 4, 1, 4, 4,
               unit="bytes", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 12884901888}, {"color": "red", "value": 17179869184}
               ]}, graph_mode="area"),
        p_stat(4, "CPU Total Contenedores", 'sum(rate(container_cpu_usage_seconds_total{job="cadvisor-vm103",name!=""}[5m]))', 8, 1, 4, 4,
               unit="short", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 3}, {"color": "red", "value": 6}
               ]}, graph_mode="area", decimals=2),
        p_stat(5, "Apps Nativas Sanas", 'sum(homelab_app_native_health)', 12, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 8}, {"color": "green", "value": 9}]},
               graph_mode="none", decimals=0),
        p_stat(6, "Healthchecks Unhealthy", 'count(homelab_docker_container_health{status="unhealthy"} == 1) or vector(0)', 16, 1, 4, 4,
               thresholds=TH_ZERO_GOOD, graph_mode="none", decimals=0),
        p_stat(7, "Contenedores con Reinicios", 'count(homelab_docker_container_restarts > 0) or vector(0)', 20, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "yellow", "value": 1}, {"color": "red", "value": 3}]},
               graph_mode="none", decimals=0),

        p_row(8, "Salud Nativa de Apps y Top Consumo", 5),
        p_stat(9, "Salud Nativa de Apps VM103", 'homelab_app_native_health', 0, 6, 24, 4,
               thresholds=TH_UP, mappings=MAP_HEALTHY, color_mode="background_solid", graph_mode="none",
               legend="{{service}}", instant=True, text_mode="value_and_name"),
        p_bargauge(10, "Top 12 Contenedores por RAM (Working Set)", [
            make_target('topk(12, container_memory_working_set_bytes{job="cadvisor-vm103",name!=""})', '{{name}}', 'A', instant=True)
        ], 0, 10, 12, 9, unit="bytes", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "yellow", "value": 1073741824}, {"color": "red", "value": 2147483648}
        ]}, display_mode="gradient"),
        p_bargauge(11, "Top 12 Contenedores por CPU (cores)", [
            make_target('topk(12, sum by (name) (rate(container_cpu_usage_seconds_total{job="cadvisor-vm103",name!=""}[5m])))', '{{name}}', 'A', instant=True)
        ], 12, 10, 12, 9, unit="short", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "yellow", "value": 0.5}, {"color": "red", "value": 1.5}
        ]}, display_mode="gradient", decimals=3),

        p_row(12, "Red y Latencia por Contenedor", 19),
        p_ts(13, "Top 8 Tráfico Red RX (bytes/s)", [
            make_target('topk(8, sum by (name) (rate(container_network_receive_bytes_total{job="cadvisor-vm103",name!=""}[5m])))', '{{name}}', 'A')
        ], 0, 20, 12, 8, unit="Bps", fill=22),
        p_ts(14, "Top 8 Tráfico Red TX (bytes/s)", [
            make_target('topk(8, sum by (name) (rate(container_network_transmit_bytes_total{job="cadvisor-vm103",name!=""}[5m])))', '{{name}}', 'A')
        ], 12, 20, 12, 8, unit="Bps", fill=22),
        p_ts(15, "Evolución RAM Top 8 Contenedores", [
            make_target('topk(8, container_memory_working_set_bytes{job="cadvisor-vm103",name!=""})', '{{name}}', 'A')
        ], 0, 28, 14, 7, unit="bytes", fill=18),
        p_bargauge(16, "Latencia Probes Nativas (s)", [
            make_target('homelab_app_native_probe_duration_seconds', '{{service}}', 'A', instant=True)
        ], 14, 28, 10, 7, unit="s", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "yellow", "value": 0.5}, {"color": "red", "value": 2}
        ]}, display_mode="lcd", decimals=3),
    ]
    return wrap_dashboard("homelab-vm103-containers-iac", "Homelab · Docker VM103 (cAdvisor)",
                          ["homelab", "docker", "cadvisor", "vm103", "iac"], panels)


def build_storage():
    panels = [
        p_row(1, "Salud Física de Discos, ZFS y Backups PBS", 0),
        p_stat(2, "ZFS nvme-pool", 'homelab_zfs_healthy', 0, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_HEALTHY, graph_mode="none", legend="{{pool}}"),
        p_stat(3, "PBS Último Backup", 'homelab_pbs_last_task_success{kind="backup"}', 4, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_OK_FAIL, graph_mode="none"),
        p_stat(4, "Errores Recogida Storage", 'homelab_storage_collection_errors', 8, 1, 4, 4,
               thresholds=TH_ZERO_GOOD, graph_mode="none", decimals=0),
        p_stat(5, "Salud SMART NVMe (5 Discos)", 'homelab_smart_healthy', 12, 1, 12, 4,
               thresholds=TH_UP, mappings=MAP_HEALTHY, color_mode="background_solid", graph_mode="none",
               legend="{{node}} {{device}}", instant=True, text_mode="value_and_name"),

        p_row(6, "Capacidad Visual: ZFS, PBS y Thin Pools", 5),
        p_gauge(7, "ZFS nvme-pool (%)", 'homelab_zfs_capacity_percent', 0, 6, 5, 7,
                unit="percent", thresholds=TH_PCT_SOFT),
        p_gauge(8, "PBS Datastore Usado (%)", '100 * homelab_pbs_datastore_bytes{kind="used"} / ignoring(kind) homelab_pbs_datastore_bytes{kind="total"}', 5, 6, 5, 7,
                unit="percent", thresholds=TH_PCT_SOFT),
        p_pie(9, "PBS Datastore (Usado vs Libre)", [
            make_target('homelab_pbs_datastore_bytes{kind="used"}', 'Usado', 'A', instant=True),
            make_target('homelab_pbs_datastore_bytes{kind="avail"}', 'Disponible', 'B', instant=True),
        ], 10, 6, 7, 7, unit="bytes"),
        p_bargauge(10, "LVM Thin Pools (Data & Metadata)", [
            make_target('homelab_thin_usage_percent', '{{node}} · {{pool}} ({{kind}})', 'A', instant=True)
        ], 17, 6, 7, 7, unit="percent", mn=0, mx=100, thresholds=TH_PCT_SOFT, display_mode="gradient"),

        p_row(11, "Filesystems Raíz y Rendimiento I/O", 13),
        p_bargauge(12, "Uso Filesystem Raíz por Host (%)", [
            make_target('100 * (1 - node_filesystem_avail_bytes{mountpoint="/",fstype!~"tmpfs|overlay|squashfs"} / node_filesystem_size_bytes{mountpoint="/",fstype!~"tmpfs|overlay|squashfs"})', '{{node}}', 'A', instant=True)
        ], 0, 14, 10, 8, unit="percent", mn=0, mx=100, thresholds=TH_PCT_SOFT, display_mode="gradient"),
        p_ts(13, "I/O de Disco por Host (Lectura + Escritura)", [
            make_target('sum by (node) (rate(node_disk_read_bytes_total[5m]) + rate(node_disk_written_bytes_total[5m]))', '{{node}}', 'A')
        ], 10, 14, 14, 8, unit="Bps", fill=25),
    ]
    return wrap_dashboard("homelab-storage", "Homelab · Storage & PBS",
                          ["homelab", "storage", "zfs", "pbs", "smart"], panels)


def build_truenas():
    panels = [
        p_row(1, "Estado de TrueNAS SCALE (VM 108)", 0),
        p_stat(2, "Pool ZFS Salud", 'homelab_truenas_pool_healthy', 0, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_HEALTHY, graph_mode="none"),
        p_stat(3, "API Colector", 'homelab_collection_success{source="truenas"}', 4, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_OK_FAIL, graph_mode="none"),
        p_stat(4, "Alertas Críticas/Warn", 'sum(homelab_truenas_alerts{level=~"WARNING|ERROR|CRITICAL|ALERT"}) or vector(0)', 8, 1, 4, 4,
               thresholds=TH_ZERO_GOOD, graph_mode="none", decimals=0),
        p_stat(5, "Discos Detectados", 'homelab_truenas_disks', 12, 1, 4, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]}, graph_mode="none", decimals=0),
        p_stat(6, "Último Snapshot", 'homelab_truenas_snapshot_task_success', 16, 1, 4, 4,
               thresholds=TH_UP, mappings=MAP_OK_FAIL, graph_mode="none"),
        p_stat(7, "Errores Scrub / Scan", 'homelab_truenas_scan_errors', 20, 1, 4, 4,
               thresholds=TH_ZERO_GOOD, graph_mode="none", decimals=0),

        p_row(8, "Capacidad del Pool ZFS y Tareas", 5),
        p_gauge(9, "Capacidad Pool Usada (%)", 'homelab_truenas_pool_usage_percent', 0, 6, 6, 8,
                unit="percent", thresholds=TH_PCT_SOFT),
        p_pie(10, "Espacio Pool TrueNAS (Asignado vs Libre)", [
            make_target('homelab_truenas_pool_bytes{kind="allocated"}', 'Asignado', 'A', instant=True),
            make_target('homelab_truenas_pool_bytes{kind="free"}', 'Libre', 'B', instant=True),
        ], 6, 6, 9, 8, unit="bytes"),
        p_bargauge(11, "Alertas por Severidad", [
            make_target('homelab_truenas_alerts', '{{level}}', 'A', instant=True)
        ], 15, 6, 9, 8, unit="short", thresholds={"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "yellow", "value": 1}, {"color": "red", "value": 3}
        ]}, display_mode="lcd", decimals=0),

        p_row(12, "Evolución Histórica del Pool y Tareas Programadas", 14),
        p_ts(13, "Evolución Ocupación Pool (%)", [
            make_target('homelab_truenas_pool_usage_percent', 'Pool {{pool_id}} (%)', 'A')
        ], 0, 15, 14, 7, unit="percent", fill=25, mn=0, mx=100),
        p_bargauge(14, "Tareas Configuradas vs Habilitadas & SMART", [
            make_target('homelab_truenas_tasks', 'Tareas {{kind}} (total)', 'A', instant=True),
            make_target('homelab_truenas_tasks_enabled', 'Tareas {{kind}} (activas)', 'B', instant=True),
            make_target('homelab_truenas_smart_disks_with_results', 'Discos SMART con resultados', 'C', instant=True),
        ], 14, 15, 10, 7, unit="short", thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]},
            display_mode="gradient", decimals=0),
    ]
    return wrap_dashboard("homelab-truenas", "Homelab · TrueNAS SCALE",
                          ["homelab", "truenas", "zfs", "storage"], panels)


def build_ai():
    panels = [
        p_row(1, "Uso de IA — Hermes Agent & OpenWebUI", 0),
        p_stat(2, "Coste Estimado Hermes", 'homelab_hermes_recorded_cost_usd{kind="estimated"}', 0, 1, 6, 4,
               unit="currencyUSD", thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 5}, {"color": "red", "value": 20}
               ]}, graph_mode="area", decimals=4),
        p_stat(3, "Sesiones Hermes", 'homelab_hermes_sessions', 6, 1, 6, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "purple", "value": None}]},
               graph_mode="area", decimals=0),
        p_stat(4, "Chats OpenWebUI", 'homelab_openwebui_chats', 12, 1, 6, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]},
               graph_mode="area", decimals=0),
        p_stat(5, "Llamadas API Hermes", 'sum(homelab_hermes_usage{kind=~".*count"})', 18, 1, 6, 4,
               thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}]},
               graph_mode="area", decimals=0),

        p_row(6, "Desglose de Tokens y Cobertura de Coste", 5),
        p_pie(7, "Distribución de Tokens Hermes", [
            make_target('homelab_hermes_usage{kind=~".*tokens"}', '{{kind}}', 'A', instant=True)
        ], 0, 6, 10, 8, unit="short"),
        p_bargauge(8, "Métricas de Uso Hermes (Tokens / Llamadas)", [
            make_target('homelab_hermes_usage', '{{kind}}', 'A', instant=True)
        ], 10, 6, 14, 8, unit="short", thresholds={"mode": "absolute", "steps": [
            {"color": "blue", "value": None}, {"color": "purple", "value": 10000000}
        ]}, display_mode="gradient", decimals=0),

        p_row(9, "Evolución Histórica", 14),
        p_ts(10, "Tokens Acumulados Hermes", [
            make_target('homelab_hermes_usage{kind=~".*tokens"}', '{{kind}}', 'A')
        ], 0, 15, 14, 7, unit="short", fill=25),
        p_bargauge(11, "Sesiones por Estado de Coste", [
            make_target('homelab_hermes_cost_sessions', '{{status}}', 'A', instant=True)
        ], 14, 15, 10, 7, unit="short", thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}]},
            display_mode="lcd", decimals=0),
    ]
    return wrap_dashboard("homelab-ai", "Homelab · Uso de IA",
                          ["homelab", "ai", "hermes", "openwebui"], panels)


def build_ha():
    panels = [
        p_row(1, "Estado de Home Assistant OS (VM 107)", 0),
        p_stat(2, "Colector API HA", 'homelab_collection_success{source="homeassistant"}', 0, 1, 5, 5,
               thresholds=TH_UP, mappings=MAP_UP_DOWN, graph_mode="none"),
        p_gauge(3, "Disponibilidad Entidades (%)", '100 * sum(homelab_ha_entities{status="available"}) / sum(homelab_ha_entities)', 5, 1, 7, 5,
                unit="percent", thresholds={"mode": "absolute", "steps": [
                    {"color": "red", "value": None}, {"color": "yellow", "value": 85}, {"color": "green", "value": 95}
                ]}),
        p_stat(4, "Total Entidades", 'sum(homelab_ha_entities)', 12, 1, 6, 5,
               thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]}, graph_mode="area", decimals=0),
        p_stat(5, "Entidades No Disponibles", 'sum(homelab_ha_entities{status="unavailable"}) or vector(0)', 18, 1, 6, 5,
               thresholds={"mode": "absolute", "steps": [
                   {"color": "green", "value": None}, {"color": "yellow", "value": 1}, {"color": "red", "value": 5}
               ]}, graph_mode="area", decimals=0),

        p_row(6, "Distribución de Entidades y Sensores de Infraestructura", 6),
        p_pie(7, "Entidades por Estado", [
            make_target('sum by (status) (homelab_ha_entities)', '{{status}}', 'A', instant=True)
        ], 0, 7, 9, 8, unit="short"),
        p_bargauge(8, "Entidades por Dominio", [
            make_target('sum by (domain) (homelab_ha_entities)', '{{domain}}', 'A', instant=True)
        ], 9, 7, 15, 8, unit="short", thresholds={"mode": "absolute", "steps": [{"color": "blue", "value": None}]},
            display_mode="gradient", decimals=0),

        p_row(9, "Sensores de Infraestructura en Home Assistant", 15),
        p_bargauge(10, "Lectura Actual de Sensores Infra", [
            make_target('homelab_ha_infrastructure_sensor', '{{sensor}} ({{unit}})', 'A', instant=True)
        ], 0, 16, 11, 8, unit="short", thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}]},
            display_mode="lcd", decimals=2),
        p_ts(11, "Evolución Sensores de Infraestructura", [
            make_target('homelab_ha_infrastructure_sensor', '{{sensor}} ({{unit}})', 'A')
        ], 11, 16, 13, 8, unit="short", fill=20),
    ]
    return wrap_dashboard("homelab-homeassistant", "Homelab · Home Assistant",
                          ["homelab", "homeassistant", "domotica"], panels)


def main():
    root = pathlib.Path("/home/<TU_USUARIO>/projects/homelab-services-vm103")
    outputs = {
        root / "infra/prometheus-vm103/dashboards/homelab-noc-executive-iac.json": build_noc(),
        root / "infra/prometheus-vm103/dashboards/homelab-opnsense-telegraf-iac.json": build_opnsense(),
        root / "infra/prometheus-vm103/dashboards/homelab-traefik-ha-iac.json": build_traefik(),
        root / "infra/prometheus-vm103/dashboards/homelab-pve-cluster-iac.json": build_pve(),
        root / "infra/prometheus-vm103/dashboards/homelab-vm103-containers-iac.json": build_docker(),
        root / "infra/grafana-observability-v2/homelab-storage.json": build_storage(),
        root / "infra/grafana-observability-v2/homelab-truenas.json": build_truenas(),
        root / "infra/grafana-observability-v2/homelab-ai.json": build_ai(),
        root / "infra/grafana-observability-v2/homelab-homeassistant.json": build_ha(),
    }
    for path, obj in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
        print(f"WROTE {path.relative_to(root)} ({len(obj['panels'])} panels)")


if __name__ == "__main__":
    main()
