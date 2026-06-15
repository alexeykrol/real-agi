#!/usr/bin/env python3
"""Audit the Real AGI markdown corpus and emit machine-readable outputs.

The repository is intentionally a public concept register rather than a code
project. This script turns that register into a small, reproducible inventory:
files, frontmatter, language mirrors, local link health, vertical stages, and a
static portfolio dashboard.
"""

from __future__ import annotations

import argparse
import html
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote


MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)")
RAW_URL_RE = re.compile(r"https?://[^\s)>\"]+")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
TODO_RE = re.compile(
    r"\b(TODO|FIXME|WIP|not built|not yet built|missing|drafts?|designed, still TODO)\b"
    r"|не построено|не хватает|черновик|черновики|не собран|не подключ",
    re.IGNORECASE,
)
STAGE_RE = re.compile(r"\*\*(?:Stage|Стадия):\*\*\s*([^\n]+)")
TABLE_ROW_RE = re.compile(r"^\|\s*\[?([^|\]]+)\]?(?:\([^)]+\))?\s*\|\s*([^|]+)\|\s*([^|]+)\|", re.MULTILINE)


@dataclass
class FileRecord:
    path: str
    language: str
    section: str
    title: str | None
    frontmatter: dict[str, str]
    line_count: int
    word_count: int
    heading_count: int
    local_links: int
    external_links: int
    todo_hits: int


@dataclass
class LinkIssue:
    path: str
    line: int
    kind: str
    target: str
    detail: str


@dataclass
class VerticalRecord:
    language: str
    slug: str
    path: str
    title: str | None
    stage: str | None
    stage_bucket: str
    summary: str | None


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def posix(path: Path) -> str:
    return path.as_posix()


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end == -1:
        return {}
    block = text[4:end].strip()
    data: dict[str, str] = {}
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def first_heading(text: str) -> str | None:
    match = HEADING_RE.search(text)
    if not match:
        return None
    title = match.group(2).strip()
    return re.sub(r"\s*<a id=\"[^\"]+\"></a>\s*", "", title)


def classify(path: Path) -> tuple[str, str]:
    parts = path.parts
    if parts and parts[0] in {"Ru", "Eng"}:
        language = parts[0]
        section = parts[1] if len(parts) > 1 else "(root)"
        return language, section
    if parts and parts[0] == "strategy":
        return "mixed", "strategy"
    return "root", parts[0] if parts else "root"


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def split_target(target: str) -> tuple[str, str | None]:
    clean = target.strip()
    if "#" in clean:
        before, after = clean.split("#", 1)
        return before, after
    return clean, None


def is_external(target: str) -> bool:
    lower = target.lower()
    return lower.startswith(("http://", "https://", "mailto:", "tel:"))


def check_local_link(repo: Path, file_path: Path, target: str) -> tuple[str | None, str]:
    target_path, _anchor = split_target(target)
    target_path = unquote(target_path)
    if not target_path:
        return None, "anchor-only"
    if target_path.startswith("/"):
        candidate = repo / target_path.lstrip("/")
        if candidate.exists():
            return "root_absolute_local_link", "Root-absolute link exists locally but is fragile outside repo-aware renderers."
        return "missing_root_absolute_link", f"Root-absolute target does not exist locally: {candidate}"
    candidate = (file_path.parent / target_path).resolve()
    try:
        candidate.relative_to(repo.resolve())
    except ValueError:
        return "escapes_repo", f"Target resolves outside repository: {candidate}"
    if candidate.exists():
        return None, "ok"
    return "missing_local_target", f"Resolved target does not exist: {candidate}"


def stage_bucket(stage: str | None) -> str:
    if not stage:
        return "unknown"
    s = stage.lower()
    if "prototype" in s or "прототип" in s:
        return "prototype"
    if re.match(r"^(working|работает|работающий|рабочий)\b", s):
        return "working"
    if any(token in s for token in ["draft", "чернов", "design", "spec", "mock", "спека", "мок", "проект"]):
        return "draft/design"
    if any(token in s for token in ["knowledge base", "база знаний"]):
        return "knowledge"
    if (
        any(token in s for token in ["working", "release", "deployed", "production", "отгруж", "продакшен"])
        or re.search(r"\blive\b", s)
        or "работ" in s
        or "рабоч" in s
    ):
        return "working"
    return "other"


def extract_vertical_summary(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("> **Part of") or stripped.startswith("> **Часть"):
            return re.sub(r"\s+", " ", stripped.lstrip("> ").strip())
    return None


def extract_stage(text: str) -> str | None:
    match = STAGE_RE.search(text)
    if not match:
        return None
    value = match.group(1).strip()
    value = re.sub(r"\s+", " ", value)
    return value.rstrip(".")


def md_files(repo: Path) -> list[Path]:
    return sorted(p for p in repo.rglob("*.md") if ".git" not in p.parts)


def audit(repo: Path) -> dict:
    files: list[FileRecord] = []
    link_issues: list[LinkIssue] = []
    verticals: list[VerticalRecord] = []
    external_domains: Counter[str] = Counter()

    for path in md_files(repo):
        rel = path.relative_to(repo)
        text = read_text(path)
        fm = parse_frontmatter(text)
        title = fm.get("title") or first_heading(text)
        language, section = classify(rel)
        md_links = list(MD_LINK_RE.finditer(text))
        local_count = 0
        external_count = 0

        for match in md_links:
            target = match.group(2).strip()
            if is_external(target):
                external_count += 1
                domain_match = re.match(r"https?://([^/]+)", target, re.IGNORECASE)
                if domain_match:
                    external_domains[domain_match.group(1).lower()] += 1
                continue
            local_count += 1
            kind, detail = check_local_link(repo, path, target)
            if kind:
                link_issues.append(
                    LinkIssue(
                        path=posix(rel),
                        line=line_number(text, match.start()),
                        kind=kind,
                        target=target,
                        detail=detail,
                    )
                )

        for raw_url in RAW_URL_RE.findall(text):
            domain_match = re.match(r"https?://([^/]+)", raw_url, re.IGNORECASE)
            if domain_match:
                external_domains[domain_match.group(1).lower()] += 1

        record = FileRecord(
            path=posix(rel),
            language=language,
            section=section,
            title=title,
            frontmatter=fm,
            line_count=text.count("\n") + 1,
            word_count=len(re.findall(r"\w+", text, re.UNICODE)),
            heading_count=len(HEADING_RE.findall(text)),
            local_links=local_count,
            external_links=external_count,
            todo_hits=len(TODO_RE.findall(text)),
        )
        files.append(record)

        parts = rel.parts
        if (
            len(parts) >= 3
            and parts[0] in {"Ru", "Eng"}
            and parts[1] == "3_Verticals"
            and parts[-1] == "README.md"
            and len(parts) > 3
        ):
            slug = parts[2]
            verticals.append(
                VerticalRecord(
                    language=parts[0],
                    slug=slug,
                    path=posix(rel),
                    title=title,
                    stage=extract_stage(text),
                    stage_bucket=stage_bucket(extract_stage(text)),
                    summary=extract_vertical_summary(text),
                )
            )

    ru_paths = {posix(p.relative_to(repo))[3:] for p in repo.glob("Ru/**/*.md")}
    eng_paths = {posix(p.relative_to(repo))[4:] for p in repo.glob("Eng/**/*.md")}
    mirror = {
        "ru_count": len(ru_paths),
        "eng_count": len(eng_paths),
        "missing_in_eng": sorted(ru_paths - eng_paths),
        "missing_in_ru": sorted(eng_paths - ru_paths),
    }

    fm_counter = Counter("with_frontmatter" if f.frontmatter else "missing_frontmatter" for f in files)
    status_counter = Counter(f.frontmatter.get("status", "(missing)") for f in files)
    register_counter = Counter(f.frontmatter.get("register", "(missing)") for f in files)
    language_counter = Counter(f.language for f in files)
    section_counter = Counter(f"{f.language}/{f.section}" for f in files)
    stage_counter = Counter(v.stage_bucket for v in verticals)
    issue_counter = Counter(i.kind for i in link_issues)

    build_files = [
        "package.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "package-lock.json",
        "pyproject.toml",
        "requirements.txt",
        "Cargo.toml",
        "go.mod",
        "Makefile",
    ]
    present_build_files = [name for name in build_files if (repo / name).exists()]

    return {
        "schema_version": "real_agi.corpus_audit.v1",
        "repo": {
            "root": str(repo.resolve()),
            "file_count": len(files),
            "markdown_count": len(files),
            "present_build_files": present_build_files,
        },
        "counts": {
            "languages": dict(language_counter),
            "sections": dict(section_counter),
            "frontmatter": dict(fm_counter),
            "status": dict(status_counter),
            "register": dict(register_counter),
            "stage_buckets": dict(stage_counter),
            "link_issue_kinds": dict(issue_counter),
            "external_domains_top": dict(external_domains.most_common(20)),
        },
        "mirror": mirror,
        "files": [asdict(f) for f in files],
        "verticals": [asdict(v) for v in sorted(verticals, key=lambda v: (v.language, v.slug))],
        "link_issues": [asdict(i) for i in link_issues],
        "generated_findings": generated_findings(files, verticals, link_issues, mirror, present_build_files),
    }


def generated_findings(
    files: list[FileRecord],
    verticals: list[VerticalRecord],
    link_issues: list[LinkIssue],
    mirror: dict,
    present_build_files: list[str],
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    fm_missing = [f for f in files if not f.frontmatter and f.language in {"Ru", "Eng"}]
    root_abs = [i for i in link_issues if i.kind in {"root_absolute_local_link", "missing_root_absolute_link"}]
    missing_local = [i for i in link_issues if i.kind.startswith("missing_")]
    unknown_stage = [v for v in verticals if not v.stage]

    if not present_build_files:
        findings.append(
            {
                "severity": "high",
                "title": "Repository is not runnable as code",
                "evidence": ["No package.json, pyproject.toml, requirements.txt, Makefile, go.mod, or Cargo.toml found."],
                "recommendation": "Treat this repo as a public concept register; attach runnable project repos or add a minimal registry/test harness.",
            }
        )
    if fm_missing:
        findings.append(
            {
                "severity": "medium",
                "title": "Frontmatter contract is only partially implemented",
                "evidence": [f"{len(fm_missing)} Ru/Eng markdown files have no YAML frontmatter."],
                "recommendation": "Add status/register/title metadata to every document, or soften the README claim.",
            }
        )
    if mirror["missing_in_eng"] or mirror["missing_in_ru"]:
        findings.append(
            {
                "severity": "medium",
                "title": "RU/ENG mirror is almost symmetric but has filename drift",
                "evidence": [
                    f"Missing in Eng: {mirror['missing_in_eng'][:5]}",
                    f"Missing in Ru: {mirror['missing_in_ru'][:5]}",
                ],
                "recommendation": "Normalize the divergent filenames or add an explicit mirror exception map.",
            }
        )
    if root_abs:
        findings.append(
            {
                "severity": "medium",
                "title": "Root-absolute Markdown links are fragile on GitHub and local renderers",
                "evidence": [f"{len(root_abs)} root-absolute local links found."],
                "recommendation": "Use relative links inside the repo unless a site generator rewrites root paths.",
            }
        )
    if missing_local:
        findings.append(
            {
                "severity": "medium",
                "title": "Some local links do not resolve",
                "evidence": [f"{len(missing_local)} missing local targets found."],
                "recommendation": "Fix broken relative paths, especially in strategy references and cross-language links.",
            }
        )
    if unknown_stage:
        findings.append(
            {
                "severity": "low",
                "title": "Some vertical cards lack machine-extractable stage metadata",
                "evidence": [f"{len(unknown_stage)} vertical README cards have no **Stage:**/**Стадия:** marker."],
                "recommendation": "Keep the stage sentence consistent across all vertical cards.",
            }
        )
    return findings


def render_markdown(data: dict) -> str:
    repo = data["repo"]
    counts = data["counts"]
    mirror = data["mirror"]
    findings = data["generated_findings"]
    verticals = data["verticals"]
    link_issues = data["link_issues"]

    lines: list[str] = []
    lines.append("# Real AGI Corpus Audit")
    lines.append("")
    lines.append("Generated from the public markdown corpus.")
    lines.append("")
    lines.append("## Inventory")
    lines.append("")
    lines.append(f"- Markdown files: **{repo['markdown_count']}**")
    lines.append(f"- Build/run manifests found: **{', '.join(repo['present_build_files']) or 'none'}**")
    lines.append(f"- Languages: `{json.dumps(counts['languages'], ensure_ascii=False)}`")
    lines.append(f"- Frontmatter: `{json.dumps(counts['frontmatter'], ensure_ascii=False)}`")
    lines.append(f"- Status values: `{json.dumps(counts['status'], ensure_ascii=False)}`")
    lines.append(f"- Register values: `{json.dumps(counts['register'], ensure_ascii=False)}`")
    lines.append("")
    lines.append("## Findings")
    lines.append("")
    if findings:
        for item in findings:
            lines.append(f"### {item['severity'].upper()} — {item['title']}")
            for evidence in item["evidence"]:
                lines.append(f"- Evidence: {evidence}")
            lines.append(f"- Recommendation: {item['recommendation']}")
            lines.append("")
    else:
        lines.append("No generated findings.")
        lines.append("")
    lines.append("## RU/ENG Mirror")
    lines.append("")
    lines.append(f"- RU files: **{mirror['ru_count']}**")
    lines.append(f"- ENG files: **{mirror['eng_count']}**")
    lines.append(f"- Missing in ENG: `{json.dumps(mirror['missing_in_eng'], ensure_ascii=False)}`")
    lines.append(f"- Missing in RU: `{json.dumps(mirror['missing_in_ru'], ensure_ascii=False)}`")
    lines.append("")
    lines.append("## Vertical Stage Map")
    lines.append("")
    lines.append("| Lang | Slug | Stage bucket | Stage |")
    lines.append("|---|---|---:|---|")
    for v in verticals:
        lines.append(
            f"| {v['language']} | `{v['slug']}` | {v['stage_bucket']} | {v['stage'] or '(missing)'} |"
        )
    lines.append("")
    lines.append("## Link Issues")
    lines.append("")
    if link_issues:
        lines.append("| File | Line | Kind | Target |")
        lines.append("|---|---:|---|---|")
        for issue in link_issues[:200]:
            lines.append(
                f"| `{issue['path']}` | {issue['line']} | {issue['kind']} | `{issue['target']}` |"
            )
        if len(link_issues) > 200:
            lines.append(f"| ... | ... | ... | {len(link_issues) - 200} more issues omitted |")
    else:
        lines.append("No local link issues found.")
    lines.append("")
    return "\n".join(lines)


def render_dashboard(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    escaped_payload = payload.replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Real AGI Corpus Dashboard</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f7f7f4;
      --ink: #161616;
      --muted: #5f655f;
      --line: #d9d8ce;
      --panel: #ffffff;
      --accent: #146c60;
      --accent-2: #8a3ffc;
      --warn: #a14d00;
      --danger: #a62639;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font: 14px/1.45 ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    header {{
      padding: 28px clamp(20px, 4vw, 56px) 18px;
      border-bottom: 1px solid var(--line);
      background: #fbfbf8;
    }}
    h1 {{
      margin: 0 0 8px;
      font-size: clamp(28px, 4vw, 48px);
      line-height: 1.05;
      letter-spacing: 0;
    }}
    .subtitle {{
      max-width: 880px;
      color: var(--muted);
      font-size: 16px;
    }}
    main {{
      padding: 22px clamp(20px, 4vw, 56px) 44px;
      display: grid;
      gap: 22px;
    }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 12px;
    }}
    .stat, section {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: 0 1px 0 rgba(0,0,0,0.03);
    }}
    .stat {{ padding: 14px 16px; }}
    .stat strong {{
      display: block;
      font-size: 28px;
      line-height: 1;
      margin-bottom: 6px;
    }}
    .stat span {{ color: var(--muted); }}
    section {{ overflow: hidden; }}
    section h2 {{
      margin: 0;
      padding: 14px 16px;
      border-bottom: 1px solid var(--line);
      font-size: 17px;
      letter-spacing: 0;
    }}
    .section-body {{ padding: 14px 16px 18px; }}
    .findings {{
      display: grid;
      gap: 10px;
    }}
    .finding {{
      border-left: 4px solid var(--accent);
      padding: 10px 12px;
      background: #f8fbfa;
      border-radius: 6px;
    }}
    .finding.medium {{ border-color: var(--warn); background: #fff9f1; }}
    .finding.high {{ border-color: var(--danger); background: #fff6f7; }}
    .finding h3 {{
      margin: 0 0 6px;
      font-size: 15px;
    }}
    .finding p {{ margin: 4px 0; color: var(--muted); }}
    .filters {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 12px;
    }}
    input, select {{
      min-height: 34px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: white;
      color: var(--ink);
      padding: 7px 9px;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }}
    th, td {{
      text-align: left;
      vertical-align: top;
      padding: 9px 8px;
      border-bottom: 1px solid var(--line);
    }}
    th {{
      color: var(--muted);
      font-weight: 650;
      background: #fbfbf8;
      position: sticky;
      top: 0;
    }}
    code {{
      font-family: ui-monospace, "SFMono-Regular", Consolas, monospace;
      font-size: 12px;
    }}
    .pill {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      background: #e7f4f1;
      color: var(--accent);
      white-space: nowrap;
      font-size: 12px;
      font-weight: 650;
    }}
    .pill.prototype {{ background: #eee8ff; color: var(--accent-2); }}
    .pill.draft {{ background: #fff1df; color: var(--warn); }}
    .pill.unknown {{ background: #eeeeea; color: var(--muted); }}
    .table-wrap {{ max-height: 560px; overflow: auto; border: 1px solid var(--line); border-radius: 8px; }}
    @media (max-width: 720px) {{
      table {{ min-width: 760px; }}
      .table-wrap {{ overflow-x: auto; }}
    }}
  </style>
</head>
<body>
  <header>
    <h1>Real AGI Corpus Dashboard</h1>
    <div class="subtitle">Machine-readable audit of the public concept register: documents, vertical stages, mirror drift, and local link health.</div>
  </header>
  <main>
    <div class="stats" id="stats"></div>
    <section>
      <h2>Generated Findings</h2>
      <div class="section-body findings" id="findings"></div>
    </section>
    <section>
      <h2>Verticals</h2>
      <div class="section-body">
        <div class="filters">
          <input id="search" type="search" placeholder="Search verticals">
          <select id="lang">
            <option value="">All languages</option>
            <option value="Ru">Ru</option>
            <option value="Eng">Eng</option>
          </select>
          <select id="bucket">
            <option value="">All stages</option>
            <option value="working">working</option>
            <option value="prototype">prototype</option>
            <option value="draft/design">draft/design</option>
            <option value="knowledge">knowledge</option>
            <option value="unknown">unknown</option>
          </select>
        </div>
        <div class="table-wrap"><table id="vertical-table"></table></div>
      </div>
    </section>
    <section>
      <h2>Link Issues</h2>
      <div class="section-body">
        <div class="table-wrap"><table id="link-table"></table></div>
      </div>
    </section>
  </main>
  <script>
    const audit = {escaped_payload};
    const $ = (id) => document.getElementById(id);
    const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({{"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;","'":"&#39;"}}[ch]));
    const stats = [
      ["Markdown files", audit.repo.markdown_count],
      ["RU files", audit.mirror.ru_count],
      ["ENG files", audit.mirror.eng_count],
      ["Vertical cards", audit.verticals.length],
      ["Link issues", audit.link_issues.length],
      ["Build manifests", audit.repo.present_build_files.length]
    ];
    $("stats").innerHTML = stats.map(([label, value]) => `<div class="stat"><strong>${{value}}</strong><span>${{label}}</span></div>`).join("");
    $("findings").innerHTML = audit.generated_findings.map((f) => `
      <article class="finding ${{esc(f.severity)}}">
        <h3>${{esc(f.severity).toUpperCase()}} — ${{esc(f.title)}}</h3>
        <p>${{esc(f.evidence.join(" "))}}</p>
        <p>${{esc(f.recommendation)}}</p>
      </article>`).join("") || "<p>No generated findings.</p>";
    function stageClass(bucket) {{
      if (bucket === "draft/design") return "draft";
      if (bucket === "prototype") return "prototype";
      if (bucket === "unknown") return "unknown";
      return "";
    }}
    function renderVerticals() {{
      const q = $("search").value.toLowerCase();
      const lang = $("lang").value;
      const bucket = $("bucket").value;
      const rows = audit.verticals.filter((v) => {{
        const hay = `${{v.slug}} ${{v.title || ""}} ${{v.stage || ""}} ${{v.summary || ""}}`.toLowerCase();
        return (!q || hay.includes(q)) && (!lang || v.language === lang) && (!bucket || v.stage_bucket === bucket);
      }});
      $("vertical-table").innerHTML = `
        <thead><tr><th>Lang</th><th>Slug</th><th>Stage</th><th>Title</th><th>Path</th></tr></thead>
        <tbody>${{rows.map((v) => `
          <tr>
            <td>${{esc(v.language)}}</td>
            <td><code>${{esc(v.slug)}}</code></td>
            <td><span class="pill ${{stageClass(v.stage_bucket)}}">${{esc(v.stage_bucket)}}</span><br>${{esc(v.stage || "(missing)")}}</td>
            <td>${{esc(v.title || "")}}</td>
            <td><code>${{esc(v.path)}}</code></td>
          </tr>`).join("")}}</tbody>`;
    }}
    function renderLinks() {{
      const rows = audit.link_issues.slice(0, 300);
      $("link-table").innerHTML = `
        <thead><tr><th>File</th><th>Line</th><th>Kind</th><th>Target</th></tr></thead>
        <tbody>${{rows.map((i) => `
          <tr><td><code>${{esc(i.path)}}</code></td><td>${{i.line}}</td><td>${{esc(i.kind)}}</td><td><code>${{esc(i.target)}}</code></td></tr>
        `).join("")}}</tbody>`;
    }}
    ["search", "lang", "bucket"].forEach((id) => $(id).addEventListener("input", renderVerticals));
    renderVerticals();
    renderLinks();
  </script>
</body>
</html>
"""


def write_outputs(data: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "real_agi_corpus_audit.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "real_agi_corpus_audit.md").write_text(render_markdown(data), encoding="utf-8")
    (out_dir / "real_agi_corpus_dashboard.html").write_text(render_dashboard(data), encoding="utf-8")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit the Real AGI markdown corpus.")
    parser.add_argument("--repo", default=".", help="Path to the real-agi repository.")
    parser.add_argument("--out", required=True, help="Output directory for audit artifacts.")
    args = parser.parse_args(list(argv) if argv is not None else None)

    repo = Path(args.repo).resolve()
    out_dir = Path(args.out).resolve()
    data = audit(repo)
    write_outputs(data, out_dir)
    print(json.dumps({
        "markdown_files": data["repo"]["markdown_count"],
        "vertical_cards": len(data["verticals"]),
        "findings": len(data["generated_findings"]),
        "link_issues": len(data["link_issues"]),
        "outputs": [
            str(out_dir / "real_agi_corpus_audit.json"),
            str(out_dir / "real_agi_corpus_audit.md"),
            str(out_dir / "real_agi_corpus_dashboard.html"),
        ],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
