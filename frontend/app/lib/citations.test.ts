import { describe, expect, it } from "vitest";
import {
  keywords,
  overlap,
  resolveCitation,
  planCitations,
} from "@/app/lib/citations";
import type { Citation } from "@/app/lib/api";

/** Minimal Citation; `content` may be omitted to simulate a legacy persisted one. */
function cite(
  marker: number,
  chunk_id: string,
  content?: string,
): Citation {
  return {
    marker,
    chunk_id,
    document_id: "doc",
    filename: "f.txt",
    page: 1,
    char_start: 0,
    char_end: content ? content.length : 0,
    score: 0,
    snippet: content ?? "",
    content,
    bbox: null,
  };
}

describe("keywords / overlap", () => {
  it("tokenizes, lowercases, and drops stopwords", () => {
    expect(keywords("The Reimbursement covers TUITION")).toEqual(
      new Set(["reimbursement", "covers", "tuition"]),
    );
  });

  it("is null-safe for missing content (legacy citations)", () => {
    expect(keywords(undefined)).toEqual(new Set());
    expect(keywords(null)).toEqual(new Set());
    expect(keywords("")).toEqual(new Set());
  });

  it("counts shared keywords", () => {
    expect(overlap(keywords("alpha beta gamma"), keywords("beta gamma delta"))).toBe(2);
  });
});

describe("resolveCitation (re-routing margin)", () => {
  const claim = "The reimbursement covers tuition.";

  it("re-routes to a clearly-better-overlapping chunk", () => {
    const labeled = cite(1, "A", "an orphan fragment to backend services");
    const better = cite(2, "B", "The reimbursement covers tuition and books");
    const got = resolveCitation(labeled, claim, [labeled, better]);
    expect(got.chunk_id).toBe("B"); // wins by 3 >= REROUTE_MARGIN
  });

  it("keeps the model's chunk on a near-tie", () => {
    const labeled = cite(1, "A", "tuition reimbursement summary");
    const other = cite(2, "B", "reimbursement covers tuition policy details");
    // labeled overlaps 2, other overlaps 3 -> diff 1 < margin -> keep labeled.
    expect(resolveCitation(labeled, claim, [labeled, other]).chunk_id).toBe("A");
  });

  it("does not throw when content is missing", () => {
    const labeled = cite(1, "A");
    const other = cite(2, "B");
    expect(() => resolveCitation(labeled, claim, [labeled, other])).not.toThrow();
    expect(resolveCitation(labeled, claim, [labeled, other]).chunk_id).toBe("A");
  });
});

describe("planCitations", () => {
  it("assigns academic first-appearance numbers and reuses a source's number", () => {
    const c1 = cite(1, "A", "onboarding alpha covers the first steps");
    const c2 = cite(2, "B", "reimbursement beta covers the policy");
    const text =
      "Alpha covers onboarding.[1] Beta covers reimbursement.[2] Gamma covers onboarding again.[1]";
    const { rendered } = planCitations(text, [c1, c2]);

    const displays = [...rendered.values()].map((r) => r.display);
    expect(displays).toEqual([1, 2, 1]); // third reuses the first source's number
    const chunks = [...rendered.values()].map((r) => r.citation.chunk_id);
    expect(chunks).toEqual(["A", "B", "A"]);
  });

  it("drops out-of-range markers the model invented", () => {
    const c1 = cite(1, "A", "the reimbursement covers tuition and books");
    const text = "The reimbursement covers tuition.[1] Something else.[4]";
    const { rendered } = planCitations(text, [c1]);
    expect(rendered.size).toBe(1);
  });

  it("collapses adjacent markers that re-route to the same source", () => {
    const a = cite(1, "A", "an orphan fragment to backend services");
    const b = cite(2, "B", "another unrelated snippet entirely");
    const c = cite(3, "C", "The reimbursement covers tuition and books");
    // The model hedges one claim with [1][2]; both re-route to C.
    const text = "The reimbursement covers tuition.[1][2]";
    const { rendered } = planCitations(text, [a, b, c]);
    expect(rendered.size).toBe(1);
    expect([...rendered.values()][0].citation.chunk_id).toBe("C");
  });

  it("hides a chip whose passage doesn't support the claim (relevance gate)", () => {
    const c1 = cite(1, "A", "completely unrelated zebra giraffe content");
    const text = "The reimbursement covers tuition.[1]";
    const { rendered } = planCitations(text, [c1]);
    expect(rendered.size).toBe(0); // overlap 0 < CITATION_MIN_OVERLAP
  });

  it("renders a legacy citation without content instead of crashing", () => {
    const legacy = cite(1, "A"); // content undefined
    const text = "Some claim the model made here.[1]";
    let plan!: ReturnType<typeof planCitations>;
    expect(() => {
      plan = planCitations(text, [legacy]);
    }).not.toThrow();
    // Gate bypassed for missing content -> chip still renders.
    expect(plan.rendered.size).toBe(1);
    expect([...plan.rendered.values()][0].citation.chunk_id).toBe("A");
  });
});
