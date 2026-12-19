"""Минимальный рендер Markdown -> HTML для страницы документации.

Поддерживает: заголовки, абзацы, списки, таблицы, блоки кода,
inline-код, **жирный**, *курсив*, ссылки, горизонтальные линии.
Без внешних зависимостей.
"""
from __future__ import annotations

import html
import re


def _inline(text: str) -> str:
    out = html.escape(text)
    # `код`
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    # **жирный**
    out = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)
    # *курсив*
    out = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", out)
    # ![alt](картинка) — до ссылок, иначе останется «!» и ссылка
    out = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)",
                 r'<img src="\2" alt="\1">', out)
    # [текст](ссылка)
    out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2" target="_blank">\1</a>', out)
    return out


def slug(text: str) -> str:
    s = text.lower()
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE)
    s = re.sub(r"\s+", "-", s.strip())
    return s or "sec"


def render(md: str) -> str:
    lines = md.split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)
    para: list[str] = []

    def flush_para():
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()

    while i < n:
        line = lines[i]

        # блок кода
        if line.startswith("```"):
            flush_para()
            i += 1
            buf = []
            while i < n and not lines[i].startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
            continue

        # заголовок
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            flush_para()
            level = len(m.group(1))
            text = m.group(2).strip()
            out.append(f'<h{level} id="{slug(text)}">{_inline(text)}</h{level}>')
            i += 1
            continue

        # горизонтальная линия
        if re.match(r"^---+\s*$", line):
            flush_para()
            out.append("<hr>")
            i += 1
            continue

        # таблица
        if line.strip().startswith("|") and i + 1 < n and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            flush_para()
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            t = ["<table><thead><tr>"]
            t += [f"<th>{_inline(h)}</th>" for h in header]
            t.append("</tr></thead><tbody>")
            for r in rows:
                t.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table>")
            out.append("".join(t))
            continue

        # списки
        if re.match(r"^\s*([-*]|\d+\.)\s+", line):
            flush_para()
            ordered = bool(re.match(r"^\s*\d+\.\s+", line))
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>")
            while i < n and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                item = re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i])
                out.append(f"<li>{_inline(item)}</li>")
                i += 1
            out.append(f"</{tag}>")
            continue

        # пустая строка
        if not line.strip():
            flush_para()
            i += 1
            continue

        para.append(line.strip())
        i += 1

    flush_para()
    return "\n".join(out)
