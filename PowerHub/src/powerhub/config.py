"""Configuration loading and path resolution for PowerHub."""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PACKAGE_ROOT / "config" / "powerhub.yaml"
DEFAULT_VP_WEB_CONFIG = PACKAGE_ROOT / "config" / "virtualplant_web.yaml"
WEB_DIR = PACKAGE_ROOT / "web"

SERVICE_KEYS = (
    "portal",
    "loopplay",
    "debuger",
    "bomguard",
    "benchlog",
    "virtualplant",
    "radarflow",
    "spicelab",
)

DEFAULT_SUBDOMAINS: dict[str, tuple[str, ...]] = {
    "portal": ("", "portal", "tools", "hub"),
    "loopplay": ("loop", "loopplay"),
    "debuger": ("debug", "debuger"),
    "bomguard": ("bom", "bomguard"),
    "benchlog": ("bench", "benchlog"),
    "virtualplant": ("plant", "virtualplant"),
    "radarflow": ("radar", "radarflow"),
    "spicelab": ("spice", "spicelab"),
}

SECTION_KEYS: dict[str, tuple[str, ...]] = {
    "server": ("host", "port", "base_domain", "extra_domains", "public_scheme"),
    "subdomains": SERVICE_KEYS,
    "loopplay": ("enabled", "web_dir"),
    "debuger": ("enabled", "web_dir"),
    "bomguard": ("enabled", "reports_dir", "examples_dir", "default_rules"),
    "benchlog": ("enabled", "plan", "workspace"),
    "virtualplant": (
        "enabled", "preset", "presets_dir", "web_dir", "records_dir", "enable_extra_protocols", "server_config",
        "web_only_config",
    ),
    "radarflow": ("enabled", "output_dirs", "topics_dir", "examples_dir", "render_out_dir"),
    "spicelab": ("enabled", "output_dirs", "experiments_dir", "run_out_dir", "allow_run", "ltspice"),
}


class PowerHubError(Exception):
    """User-facing configuration or runtime error."""


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    base_domain: str = "localhost"
    extra_domains: tuple[str, ...] = ()
    public_scheme: str = ""


@dataclass(frozen=True)
class StaticServiceConfig:
    enabled: bool
    web_dir: Path


@dataclass(frozen=True)
class BOMGuardConfig:
    enabled: bool
    reports_dir: Path
    examples_dir: Path
    default_rules: Path


@dataclass(frozen=True)
class BenchLogConfig:
    enabled: bool
    plan: Path
    workspace: Path


@dataclass(frozen=True)
class VirtualPlantConfig:
    enabled: bool
    preset: str
    presets_dir: Path
    web_dir: Path
    records_dir: Path
    enable_extra_protocols: bool
    server_config: Path
    web_only_config: Path


@dataclass(frozen=True)
class RadarFlowConfig:
    enabled: bool
    output_dirs: tuple[Path, ...]
    topics_dir: Path
    examples_dir: Path
    render_out_dir: Path


@dataclass(frozen=True)
class SpiceLabConfig:
    enabled: bool
    output_dirs: tuple[Path, ...]
    experiments_dir: Path
    run_out_dir: Path
    allow_run: bool
    ltspice: str


@dataclass(frozen=True)
class HubConfig:
    config_path: Path
    server: ServerConfig
    subdomains: dict[str, tuple[str, ...]]
    loopplay: StaticServiceConfig
    debuger: StaticServiceConfig
    bomguard: BOMGuardConfig
    benchlog: BenchLogConfig
    virtualplant: VirtualPlantConfig
    radarflow: RadarFlowConfig
    spicelab: SpiceLabConfig
    max_body_bytes: int = 90 * 1024 * 1024

    def all_base_domains(self) -> tuple[str, ...]:
        """Deduplicated base domains, always keeping 'localhost' active for local testing."""
        raw = [self.server.base_domain, *self.server.extra_domains, "localhost"]
        result: list[str] = []
        for item in raw:
            clean = _norm_domain(item)
            if clean and clean not in result:
                result.append(clean)
        return tuple(result)

    def primary_subdomain(self, service_key: str) -> str:
        """Primary subdomain label used when generating links on the Portal."""
        labels = self.subdomains.get(service_key, ())
        if service_key == "portal":
            return labels[0] if labels else ""
        return labels[0] if labels else service_key

    def allowed_hosts_for(self, service_key: str) -> list[str]:
        """All hostnames (<sub.domain>) that upstream services should accept."""
        labels = self.subdomains.get(service_key, ())
        hosts: list[str] = []
        for domain in self.all_base_domains():
            for label in labels:
                host = f"{label}.{domain}" if label else domain
                if host not in hosts:
                    hosts.append(host)
        return hosts


DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def valid_dns_name(name: str) -> bool:
    return len(name) <= 253 and all(DNS_LABEL.fullmatch(part) for part in name.split("."))


def _norm_domain(value: str) -> str:
    clean = value.strip().lower().removesuffix(".") if isinstance(value, str) else ""
    if valid_dns_name(clean) and not clean.endswith(".ts.net"):
        try:
            ipaddress.ip_address(clean)
        except ValueError:
            return clean
    raise PowerHubError(f"主域名无效，请填写可分配子域名的 DNS 名称：{value!r}")


def _resolve(base: Path, value: Any, *, field_name: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise PowerHubError(f"配置项 {field_name} 必须是非空路径字符串")
    path = Path(value)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def _check_keys(raw: dict[str, Any], allowed: Iterable[str], where: str) -> None:
    unknown = [str(k) for k in raw if k not in allowed]
    if unknown:
        raise PowerHubError(f"{where} 含未知配置项：{', '.join(unknown)}（可用：{', '.join(allowed)}）")


class _UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                raise PowerHubError("配置项名称必须是文本")
            if key.value in seen:
                raise PowerHubError(f"第 {key.start_mark.line + 1} 行配置项重复：{key.value}")
            seen.add(key.value)
        return super().construct_mapping(node, deep)


def _section(raw: dict[str, Any], key: str) -> dict[str, Any]:
    val = raw.get(key, {})
    if not isinstance(val, dict):
        raise PowerHubError(f"配置节 {key} 必须是映射对象")
    _check_keys(val, SECTION_KEYS[key], key)
    return val


def _flag(section: dict[str, Any], name: str, key: str, default: bool) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise PowerHubError(f"{name}.{key} 只能是 true 或 false（不加引号），当前为 {value!r}")
    return value


def _load_subdomains(raw_sub: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    seen: dict[str, str] = {}
    for key in SERVICE_KEYS:
        value = raw_sub.get(key, DEFAULT_SUBDOMAINS[key])
        if not isinstance(value, (list, tuple)) or not value:
            raise PowerHubError(f"subdomains.{key} 必须是非空字符串列表")
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise PowerHubError(f"subdomains.{key} 的每一项必须是字符串")
            label = item.strip().lower()
            if not DNS_LABEL.fullmatch(label) and not (item == "" and key == "portal"):
                raise PowerHubError(f"subdomains.{key} 含非法子域名标签：{item!r}")
            if label in seen and seen[label] != key:
                raise PowerHubError(f"子域名标签 {label!r} 同时被 {seen[label]} 和 {key} 占用")
            seen[label] = key
            if label not in cleaned:
                cleaned.append(label)
        result[key] = tuple(cleaned)
    return result


def load_config(
    path: Path | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
    domain: str | None = None,
    extra_domains: list[str] | None = None,
) -> HubConfig:
    """Load YAML config with optional environment and CLI overrides."""
    config_path = (path or DEFAULT_CONFIG).resolve()
    if not config_path.is_file():
        raise PowerHubError(f"找不到配置文件：{config_path}")
    try:
        raw = yaml.load(config_path.read_text(encoding="utf-8"), Loader=_UniqueLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise PowerHubError(f"无法读取配置文件 {config_path}：{exc}") from exc
    if not isinstance(raw, dict):
        raise PowerHubError(f"配置文件顶层必须是 YAML 映射对象：{config_path}")
    _check_keys(raw, SECTION_KEYS, config_path.name)

    base = config_path.parent
    srv = _section(raw, "server")
    eff_host = host or os.environ.get("POWERHUB_HOST") or srv.get("host", "127.0.0.1")
    if not isinstance(eff_host, str) or not eff_host.strip():
        raise PowerHubError("server.host 必须是非空监听地址")
    eff_host = eff_host.strip()
    port_raw = port if port is not None else (os.environ.get("POWERHUB_PORT") or srv.get("port", 8000))
    if type(port_raw) not in (int, str):
        raise PowerHubError("server.port 必须是整数")
    try:
        eff_port = int(port_raw)
    except (TypeError, ValueError) as exc:
        raise PowerHubError(f"server.port 必须是整数：{port_raw!r}") from exc
    if not 0 <= eff_port <= 65535:
        raise PowerHubError(f"server.port 超出范围 (0-65535)：{eff_port}")

    eff_domain = _norm_domain(domain or os.environ.get("POWERHUB_DOMAIN") or srv.get("base_domain", "localhost"))

    raw_extra = srv.get("extra_domains", [])
    if not isinstance(raw_extra, list):
        raise PowerHubError("server.extra_domains 必须是列表")
    merged_extra: list[str] = []
    for item in [*raw_extra, *(extra_domains or [])]:
        clean = _norm_domain(item)
        if clean and clean != eff_domain and clean not in merged_extra:
            merged_extra.append(clean)

    public_scheme = str(srv.get("public_scheme", "")).strip().lower()
    if public_scheme not in ("", "http", "https"):
        raise PowerHubError("server.public_scheme 只能是 ''、'http' 或 'https'")

    subdomains = _load_subdomains(_section(raw, "subdomains"))

    lp = _section(raw, "loopplay")
    dg = _section(raw, "debuger")
    bg = _section(raw, "bomguard")
    bl = _section(raw, "benchlog")
    vp = _section(raw, "virtualplant")
    rf = _section(raw, "radarflow")
    sl = _section(raw, "spicelab")

    rf_out_dirs = rf.get("output_dirs", ["../../RadarFlow/out", "../data/radarflow/out"])
    sl_out_dirs = sl.get("output_dirs", ["../../SpiceLab/out", "../data/spicelab/out"])
    if not isinstance(rf_out_dirs, list) or not isinstance(sl_out_dirs, list):
        raise PowerHubError("radarflow.output_dirs 和 spicelab.output_dirs 必须是列表")

    vp_web_only = (
        _resolve(base, vp["web_only_config"], field_name="virtualplant.web_only_config")
        if vp.get("web_only_config")
        else DEFAULT_VP_WEB_CONFIG.resolve()
    )

    return HubConfig(
        config_path=config_path,
        server=ServerConfig(
            host=eff_host,
            port=eff_port,
            base_domain=eff_domain,
            extra_domains=tuple(merged_extra),
            public_scheme=public_scheme,
        ),
        subdomains=subdomains,
        loopplay=StaticServiceConfig(
            enabled=_flag(lp, "loopplay", "enabled", True),
            web_dir=_resolve(base, lp.get("web_dir", "../../LoopPlay/web"), field_name="loopplay.web_dir"),
        ),
        debuger=StaticServiceConfig(
            enabled=_flag(dg, "debuger", "enabled", True),
            web_dir=_resolve(base, dg.get("web_dir", "../../DebugER/web"), field_name="debuger.web_dir"),
        ),
        bomguard=BOMGuardConfig(
            enabled=_flag(bg, "bomguard", "enabled", True),
            reports_dir=_resolve(base, bg.get("reports_dir", "../data/bomguard/reports"), field_name="bomguard.reports_dir"),
            examples_dir=_resolve(base, bg.get("examples_dir", "../../BOMGuard/examples"), field_name="bomguard.examples_dir"),
            default_rules=_resolve(base, bg.get("default_rules", "../../BOMGuard/rules/rules.yaml"), field_name="bomguard.default_rules"),
        ),
        benchlog=BenchLogConfig(
            enabled=_flag(bl, "benchlog", "enabled", True),
            plan=_resolve(base, bl.get("plan", "../../BenchLog/examples/buck_demo/test_plan.yaml"), field_name="benchlog.plan"),
            workspace=_resolve(base, bl.get("workspace", "../data/benchlog"), field_name="benchlog.workspace"),
        ),
        virtualplant=VirtualPlantConfig(
            enabled=_flag(vp, "virtualplant", "enabled", True),
            preset=str(vp.get("preset", "buck_sync")).strip() or "buck_sync",
            presets_dir=_resolve(base, vp.get("presets_dir", "../../VirtualPlant/presets"), field_name="virtualplant.presets_dir"),
            web_dir=_resolve(base, vp.get("web_dir", "../../VirtualPlant/web"), field_name="virtualplant.web_dir"),
            records_dir=_resolve(base, vp.get("records_dir", "../data/virtualplant/records"), field_name="virtualplant.records_dir"),
            enable_extra_protocols=_flag(vp, "virtualplant", "enable_extra_protocols", False),
            server_config=_resolve(base, vp.get("server_config", "../../VirtualPlant/config/server.yaml"), field_name="virtualplant.server_config"),
            web_only_config=vp_web_only,
        ),
        radarflow=RadarFlowConfig(
            enabled=_flag(rf, "radarflow", "enabled", True),
            output_dirs=tuple(_resolve(base, p, field_name="radarflow.output_dirs") for p in rf_out_dirs),
            topics_dir=_resolve(base, rf.get("topics_dir", "../../RadarFlow/topics"), field_name="radarflow.topics_dir"),
            examples_dir=_resolve(base, rf.get("examples_dir", "../../RadarFlow/examples"), field_name="radarflow.examples_dir"),
            render_out_dir=_resolve(base, rf.get("render_out_dir", "../data/radarflow/out"), field_name="radarflow.render_out_dir"),
        ),
        spicelab=SpiceLabConfig(
            enabled=_flag(sl, "spicelab", "enabled", True),
            output_dirs=tuple(_resolve(base, p, field_name="spicelab.output_dirs") for p in sl_out_dirs),
            experiments_dir=_resolve(base, sl.get("experiments_dir", "../../SpiceLab/examples"), field_name="spicelab.experiments_dir"),
            run_out_dir=_resolve(base, sl.get("run_out_dir", "../data/spicelab/out"), field_name="spicelab.run_out_dir"),
            allow_run=_flag(sl, "spicelab", "allow_run", True),
            ltspice=str(_resolve(base, sl["ltspice"], field_name="spicelab.ltspice")) if sl.get("ltspice") else "",
        ),
    )
