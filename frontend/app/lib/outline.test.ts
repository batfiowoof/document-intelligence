import { describe, expect, it } from "vitest";
import { activeSectionId } from "@/app/components/Outline";
import type { SectionNode } from "@/app/lib/api";

function node(
  id: string,
  charStart: number,
  charEnd: number,
  children: SectionNode[] = [],
): SectionNode {
  return {
    id,
    title: id,
    path: id,
    level: 1,
    page: 1,
    char_start: charStart,
    char_end: charEnd,
    children,
  };
}

// Benefits [0,100) contains Leave [20,60) contains Parental [30,45).
const TREE: SectionNode[] = [
  node("benefits", 0, 100, [
    node("leave", 20, 60, [node("parental", 30, 45)]),
    node("pension", 60, 100),
  ]),
  node("expenses", 100, 200),
];

describe("activeSectionId", () => {
  it("returns the deepest containing section, not an ancestor", () => {
    // The whole point: a citation inside Parental Leave should light up that
    // node, not the Benefits chapter that also contains it.
    expect(activeSectionId(TREE, 35)).toBe("parental");
  });

  it("falls back to the nearest ancestor when no child matches", () => {
    expect(activeSectionId(TREE, 50)).toBe("leave");
    expect(activeSectionId(TREE, 10)).toBe("benefits");
  });

  it("resolves siblings independently", () => {
    expect(activeSectionId(TREE, 70)).toBe("pension");
    expect(activeSectionId(TREE, 150)).toBe("expenses");
  });

  it("treats char_end as exclusive", () => {
    expect(activeSectionId(TREE, 45)).toBe("leave"); // parental ends at 45
    expect(activeSectionId(TREE, 100)).toBe("expenses"); // benefits ends at 100
  });

  it("returns null with no highlight or outside every range", () => {
    expect(activeSectionId(TREE, null)).toBeNull();
    expect(activeSectionId(TREE, 999)).toBeNull();
    expect(activeSectionId([], 5)).toBeNull();
  });
});
