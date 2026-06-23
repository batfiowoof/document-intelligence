import { describe, expect, it } from "vitest";
import { buildMarkdown, exportFilename } from "@/app/lib/exportAnswer";
import type { Citation } from "@/app/lib/api";

/** Minimal Citation; `content` may be omitted to simulate a legacy persisted one
 *  (which bypasses the relevance gate, so it always renders). Mirrors
 *  citations.test.ts. */
function cite(marker: number, chunk_id: string, content?: string): Citation {
  return {
    marker,
    chunk_id,
    document_id: "doc",
    filename: `${chunk_id}.pdf`,
    page: marker,
    char_start: 0,
    char_end: content ? content.length : 0,
    score: 0,
    snippet: content ?? `snippet ${chunk_id}`,
    content,
    bbox: null,
  };
}

describe("buildMarkdown", () => {
  it("includes the question as a heading and the answer body", () => {
    const md = buildMarkdown({
      question: "What is the policy?",
      answer: "The policy renews annually.",
      citations: [],
    });
    expect(md).toContain("# What is the policy?");
    expect(md).toContain("The policy renews annually.");
  });

  it("rewrites markers to display numbers and lists unique sources", () => {
    const md = buildMarkdown({
      question: "Q",
      answer: "First fact [1] and second fact [2].",
      citations: [cite(1, "c1"), cite(2, "c2")],
    });
    expect(md).toContain("First fact [1] and second fact [2].");
    expect(md).toContain("## Sources");
    expect(md).toContain("**[1]** c1.pdf — p. 1");
    expect(md).toContain("**[2]** c2.pdf — p. 2");
    expect(md).toContain("> snippet c1");
  });

  it("drops out-of-range markers the model invented", () => {
    const md = buildMarkdown({
      question: "Q",
      answer: "Real [1] but invented [9].",
      citations: [cite(1, "c1")],
    });
    expect(md).toContain("Real [1] but invented .");
    expect(md).not.toContain("[9]");
    // Only one source listed.
    expect(md.match(/\*\*\[\d+\]\*\*/g)).toHaveLength(1);
  });

  it("renders no Sources section when nothing cites", () => {
    const md = buildMarkdown({
      question: "Q",
      answer: "Just prose, no markers.",
      citations: [],
    });
    expect(md).not.toContain("## Sources");
  });

  it("collapses two markers that resolve to the same source into one entry", () => {
    // Adjacent same-chunk markers collapse (academic-style) — one chip, one entry.
    const md = buildMarkdown({
      question: "Q",
      answer: "Hedged claim [1][1].",
      citations: [cite(1, "c1")],
    });
    expect(md.match(/\*\*\[\d+\]\*\*/g)).toHaveLength(1);
  });
});

describe("exportFilename", () => {
  it("slugifies the question into a .md filename", () => {
    expect(exportFilename("What is the policy?")).toBe("what-is-the-policy.md");
  });

  it("falls back to answer.md for an empty/symbol-only question", () => {
    expect(exportFilename("   ???  ")).toBe("answer.md");
  });
});
