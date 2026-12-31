import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import MarkdownMessage from "./MarkdownMessage";

describe("MarkdownMessage (local safe renderer)", () => {
  it("renders headings, bold, italic, lists, tables, code blocks, and citation pills", () => {
    const md = [
      "### Policy Summary",
      "",
      "Staff get **20 days** and *12 weeks* [C1] using `policy_v2`.",
      "",
      "- Item one [C1]",
      "- Item two [C2]",
      "",
      "| Year | Leave |",
      "| --- | --- |",
      "| 2025 | 20 days [C1] |",
      "| 2026 | 22 days [C2] |",
      "",
      "```json",
      '{"timeout": 30}',
      "```",
    ].join("\n");

    const html = renderToStaticMarkup(
      <MarkdownMessage
        content={md}
        citations={[
          { citation_id: "C1", document_name: "h2025.md", page_number: 1 },
          { citation_id: "C2", document_name: "h2026.md", page_number: 1 },
        ]}
        onOpenCitation={() => {}}
      />
    );

    expect(html).toContain("<h3");
    expect(html).toContain(">20 days</strong>");
    expect(html).toContain("<strong");
    expect(html).toContain("<em");
    expect(html).toContain("<code");
    expect(html).toContain("<ul");
    expect(html).toContain("<table");
    expect(html).toContain("<thead");
    expect(html).toContain("<pre");
    expect(html).toContain("h2025.md (p.1)");
    expect(html).toContain("h2026.md (p.1)");
  });

  it("escapes raw HTML and script payloads to prevent XSS injection", () => {
    const evil = 'Hello <script>alert("xss")</script> and <img src=x onerror=alert(1)> [C1]';
    const html = renderToStaticMarkup(
      <MarkdownMessage
        content={evil}
        citations={[{ citation_id: "C1", document_name: "doc.pdf", page_number: 1 }]}
        onOpenCitation={() => {}}
      />
    );

    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img ");
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;");
  });
});
