#!/usr/bin/env python3
"""Refresh the household M3U from public candidate playlists."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
BASE_PLAYLIST = ROOT / "playlist.m3u"
STATE_FILE = ROOT / "state.json"
OUTPUT_PLAYLIST = ROOT / "dist" / "household.m3u"
REPORT_FILE = ROOT / "dist" / "status.md"
FEEDS = {
    "best-fan": "https://raw.githubusercontent.com/best-fan/iptv-sources/master/cn_all.m3u8",
    "cs3306": "https://raw.githubusercontent.com/cs3306/IPTV-Sources/main/data/output/iptv_collection.m3u",
    "yy-niuma": "https://raw.githubusercontent.com/yy-niuma/live-tv/main/output/all_merged.m3u",
    "jiandantv": "https://raw.githubusercontent.com/jiandantv/IPTV2026/main/live_lite.m3u",
}
MAX_PLAYLIST_BYTES = 25_000_000
MAX_SOURCES_PER_CHANNEL = 3
SAMPLE_SECONDS = 6
PROBE_WORKERS = 16

EXTINF = re.compile(r'^#EXTINF:([^,]*),(.*)$')
GROUP = re.compile(r'\bgroup-title="([^"]*)"')
IGNORED_NAME_PARTS = ("4K", "8K", "测试", "占位", "回看", "港澳台")
CHINA_GROUP = re.compile(
    r"央视|中央|中国大陆|中国源|卫视频道|省级卫视|地方台|地方频道|省市县|国内"
)
PROVINCES = (
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
)


@dataclass(frozen=True)
class Candidate:
    channel: str
    group: str
    url: str
    origin: str


def _safe_url(value: str) -> bool:
    parsed = urlsplit(value)
    return parsed.scheme in ("http", "https") and bool(parsed.hostname) and not parsed.username


def read_playlist_text(content: str, origin: str) -> list[Candidate]:
    entries: list[Candidate] = []
    channel = ""
    group = ""
    for raw in content.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            match = EXTINF.fullmatch(line)
            if not match:
                channel, group = "", ""
                continue
            channel = match.group(2).strip()
            found = GROUP.search(match.group(1))
            group = found.group(1).strip() if found else ""
        elif channel and line and not line.startswith("#"):
            if _safe_url(line):
                entries.append(Candidate(channel, group, line, origin))
            channel = ""
    return entries


def _canonical_name(name: str) -> str:
    compact = re.sub(r"\s+", "", name).upper()
    match = re.match(r"CCTV-?(\d{1,2})(\+)?", compact)
    if match:
        return f"CCTV-{match.group(1)}{match.group(2) or ''}"
    return name.strip()


def parse_base(content: str) -> list[Candidate]:
    return read_playlist_text(content, "household")


def _is_chinese_tv_group(group: str) -> bool:
    if CHINA_GROUP.search(group):
        return True
    return any(province in group for province in PROVINCES)


def parse_feed(content: str, origin: str) -> list[Candidate]:
    result = []
    seen: set[tuple[str, str]] = set()
    for entry in read_playlist_text(content, origin):
        channel = _canonical_name(entry.channel)
        if not _is_chinese_tv_group(entry.group):
            continue
        label = entry.channel.upper()
        if any(part in label for part in IGNORED_NAME_PARTS):
            continue
        key = (channel, entry.url)
        if key in seen:
            continue
        seen.add(key)
        result.append(Candidate(channel, entry.group, entry.url, origin))
    return result


def advance_candidate_streak(url: str, passed: bool, states: dict, today=None) -> bool:
    current = states.setdefault(url, {"passes": 0, "failures": 0})
    today = today or datetime.now(timezone.utc).date()
    last_checked = current.get("last_checked")
    today_text = today.isoformat()
    if last_checked == today_text:
        return current.get("passes", 0) >= 2
    if last_checked:
        try:
            previous_date = datetime.fromisoformat(last_checked).date()
        except ValueError:
            previous_date = today
        if (today - previous_date).days > 1:
            current["passes"] = 0
            current["failures"] = 0
    current["passes"] = current.get("passes", 0) + 1 if passed else 0
    current["failures"] = 0 if passed else current.get("failures", 0) + 1
    current["last_checked"] = today_text
    return current["passes"] >= 2


def render_playlist(channels: list[Candidate]) -> str:
    lines = ["#EXTM3U"]
    for entry in channels:
        name = entry.channel.replace('"', "")
        group = entry.group.replace('"', "")
        lines.extend([
            f'#EXTINF:-1 tvg-name="{name}" group-title="{group}",{name}',
            entry.url,
        ])
    return "\n".join(lines) + "\n"


def download_text(url: str) -> str:
    request = Request(url, headers={"User-Agent": "home-iptv-refresh/1.0"})
    with urlopen(request, timeout=30) as response:
        content = response.read(MAX_PLAYLIST_BYTES + 1)
    if len(content) > MAX_PLAYLIST_BYTES:
        raise ValueError(f"source playlist exceeds {MAX_PLAYLIST_BYTES} bytes")
    return content.decode("utf-8-sig", errors="replace")


def probe(candidate: Candidate, ffmpeg: str) -> tuple[Candidate, bool, str]:
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info",
        "-protocol_whitelist", "http,https,tcp,tls,crypto",
        "-rw_timeout", "5000000", "-threads", "1", "-probesize", "1000000",
        "-analyzeduration", "1500000", "-i", candidate.url,
        "-map", "0:v:0", "-map", "0:a:0", "-t", str(SAMPLE_SECONDS),
        "-vf", "fps=2,scale=160:-2", "-threads:v", "1", "-pix_fmt", "gray",
        "-c:a", "pcm_s16le", "-f", "framemd5", "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=12)
    except subprocess.TimeoutExpired:
        return candidate, False, "timeout"
    frames = [
        line.rsplit(",", 1)[-1].strip()
        for line in result.stdout.splitlines()
        if line.startswith("0,")
    ]
    audio = any(line.startswith("1,") for line in result.stdout.splitlines())
    is_h264 = re.search(r"Video: h264\b", result.stderr) is not None
    passed = (
        result.returncode == 0
        and is_h264
        and audio
        and len(frames) >= SAMPLE_SECONDS * 2 - 2
        and len(set(frames)) >= 3
    )
    detail = "passed" if passed else "no playable audio/video sample"
    return candidate, passed, detail


def _load_states() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        value = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as temporary:
        temporary.write(content)
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def refresh() -> int:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("FFmpeg is required")

    base = parse_base(BASE_PLAYLIST.read_text(encoding="utf-8-sig"))
    if not base or len({entry.channel for entry in base}) != len(base):
        raise ValueError("base playlist must contain one URL per channel")

    active = (
        read_playlist_text(OUTPUT_PLAYLIST.read_text(encoding="utf-8-sig"), "active")
        if OUTPUT_PLAYLIST.exists()
        else base
    )
    established_channels = {entry.channel for entry in [*base, *active]}

    feeds = []
    failures = []
    for origin, url in FEEDS.items():
        try:
            feeds.extend(parse_feed(download_text(url), origin))
        except (OSError, URLError, TimeoutError, ValueError) as error:
            failures.append(f"{origin}: {error}")
    if not feeds:
        raise RuntimeError("no candidate feeds could be read")

    states = _load_states()
    by_channel: dict[str, list[Candidate]] = {}
    for candidate in [*active, *base, *feeds]:
        channel_rows = by_channel.setdefault(candidate.channel, [])
        if all(existing.url != candidate.url for existing in channel_rows):
            channel_rows.append(candidate)

    work = []
    for candidates in by_channel.values():
        selected = []
        seen_hosts = set()
        for candidate in candidates:
            host = urlsplit(candidate.url).hostname
            if host in seen_hosts:
                continue
            seen_hosts.add(host)
            selected.append(candidate)
            if len(selected) >= MAX_SOURCES_PER_CHANNEL:
                break
        work.extend(selected)

    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as executor:
        checks = list(executor.map(lambda candidate: probe(candidate, ffmpeg), work))

    checked_by_channel: dict[str, list[tuple[Candidate, bool, str]]] = {}
    for candidate, passed, detail in checks:
        advance_candidate_streak(candidate.url, passed, states)
        checked_by_channel.setdefault(candidate.channel, []).append((candidate, passed, detail))

    active_by_channel: dict[str, list[Candidate]] = {}
    for candidate in active:
        active_by_channel.setdefault(candidate.channel, []).append(candidate)

    updated = []
    retained_after_failure = 0
    removed_after_failures = 0
    for channel, checked in checked_by_channel.items():
        known_channel = channel in established_channels
        eligible = []
        for candidate, passed, _detail in checked:
            if not passed:
                continue
            passes = states.get(candidate.url, {}).get("passes", 0)
            if known_channel or passes >= 2:
                eligible.append(candidate)
        eligible_urls = {candidate.url for candidate in eligible}
        retained = []
        for candidate in active_by_channel.get(channel, []):
            if candidate.url in eligible_urls:
                continue
            failures = states.get(candidate.url, {}).get("failures", 0)
            if failures >= 2:
                removed_after_failures += 1
                continue
            if failures == 1:
                retained_after_failure += 1
            retained.append(candidate)
        updated.extend([*eligible, *retained][:MAX_SOURCES_PER_CHANNEL])

    for channel, candidates in active_by_channel.items():
        if channel not in checked_by_channel:
            updated.extend(candidates)

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    state_payload = json.dumps(states, ensure_ascii=False, indent=2) + "\n"
    _write_atomic(STATE_FILE, state_payload)
    _write_atomic(OUTPUT_PLAYLIST, render_playlist(updated))

    channel_count = len({entry.channel for entry in updated})
    backup_count = len(updated) - channel_count
    lines = [
        "# 自动更新检查",
        "",
        f"检查时间：{date}",
        f"频道：{channel_count}",
        f"备用线路：{backup_count}",
        f"连续两次日检失败后移除线路：{removed_after_failures}",
        f"本轮失败一次、暂留观察的线路：{retained_after_failure}",
        "同名线路由 VsTV 合并，播放失败时可切换其他线路。",
        "新频道需连续两天检查通过才加入。已有频道的备用线路单次通过即可加入。",
        "GitHub 云端检查结果不等同于家庭宽带实播结果。",
    ]
    if failures:
        lines.extend(["", "## 候选清单读取失败", *[f"- {item}" for item in failures]])
    _write_atomic(REPORT_FILE, "\n".join(lines) + "\n")
    print(f"checked {len(work)} sources across {channel_count} channels")
    return len(updated)


if __name__ == "__main__":
    try:
        refresh()
    except Exception as error:
        print(f"refresh failed: {error}", file=sys.stderr)
        raise
