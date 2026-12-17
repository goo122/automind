function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatInline(escapedLine: string): string {
  return escapedLine
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]]+)\]/g, '<span class="inline-cite">[$1]</span>');
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim();
  const stripped = trimmed.replace(/^\|/, "").replace(/\|$/, "");
  return stripped.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes("|") || !trimmed.includes("-")) {
    return false;
  }
  const cells = splitTableRow(trimmed);
  return cells.length > 0 && cells.every((cell) => /^:?-{2,}:?$/.test(cell));
}

export function renderSafeMarkdown(raw: string | null | undefined): string {
  if (!raw) {
    return "";
  }
  const escaped = escapeHtml(raw.replace(/\r\n/g, "\n"));
  const lines = escaped.split("\n");
  const out: string[] = [];

  let i = 0;
  let inList = false;

  const closeList = () => {
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
  };

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      closeList();
      i += 1;
      continue;
    }

    // Markdown pipe table: header row + separator row + 0+ body rows
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      closeList();
      const headers = splitTableRow(trimmed);
      out.push('<div class="md-table-wrap"><table class="md-table"><thead><tr>');
      for (const h of headers) {
        out.push(`<th>${formatInline(h)}</th>`);
      }
      out.push("</tr></thead><tbody>");
      i += 2;
      while (i < lines.length && lines[i].trim().includes("|") && !isTableSeparator(lines[i])) {
        const cells = splitTableRow(lines[i]);
        out.push("<tr>");
        for (let c = 0; c < headers.length; c += 1) {
          out.push(`<td>${formatInline(cells[c] ?? "")}</td>`);
        }
        out.push("</tr>");
        i += 1;
      }
      out.push("</tbody></table></div>");
      continue;
    }

    const headingMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      closeList();
      const level = Math.min(headingMatch[1].length + 1, 5);
      out.push(`<h${level} class="md-h">${formatInline(headingMatch[2])}</h${level}>`);
      i += 1;
      continue;
    }

    const listMatch = /^[-*]\s+(.+)$/.exec(trimmed);
    if (listMatch) {
      if (!inList) {
        out.push('<ul class="md-list">');
        inList = true;
      }
      out.push(`<li>${formatInline(listMatch[1])}</li>`);
      i += 1;
      continue;
    }

    closeList();
    out.push(`<p class="md-p">${formatInline(trimmed)}</p>`);
    i += 1;
  }

  closeList();
  return out.join("\n");
}
