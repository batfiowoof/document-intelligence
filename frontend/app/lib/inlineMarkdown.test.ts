import { describe, expect, it } from "vitest";
import { tokenizeInline } from "./inlineMarkdown";

describe("tokenizeInline", () => {
  it("returns a single text token when there is no markup", () => {
    expect(tokenizeInline("plain answer text")).toEqual([
      { type: "text", value: "plain answer text" },
    ]);
  });

  it("parses bold, keeping surrounding text", () => {
    expect(tokenizeInline("Based on **Passage 2**, the answer.")).toEqual([
      { type: "text", value: "Based on " },
      { type: "bold", value: "Passage 2" },
      { type: "text", value: ", the answer." },
    ]);
  });

  it("parses italic and code", () => {
    expect(tokenizeInline("this *year* and `code` here")).toEqual([
      { type: "text", value: "this " },
      { type: "italic", value: "year" },
      { type: "text", value: " and " },
      { type: "code", value: "code" },
      { type: "text", value: " here" },
    ]);
  });

  it("prefers bold over italic for ** delimiters", () => {
    expect(tokenizeInline("**increase**")).toEqual([
      { type: "bold", value: "increase" },
    ]);
  });

  it("handles multiple bolds in one run", () => {
    expect(tokenizeInline("**a** and **b**")).toEqual([
      { type: "bold", value: "a" },
      { type: "text", value: " and " },
      { type: "bold", value: "b" },
    ]);
  });

  it("does not italicize arithmetic with spaced asterisks", () => {
    // "0.8 * 0.5" must stay literal — the * are operators, not emphasis.
    expect(tokenizeInline("compute 0.8 * 0.5 now")).toEqual([
      { type: "text", value: "compute 0.8 * 0.5 now" },
    ]);
  });

  it("leaves an unclosed delimiter literal (streaming-safe)", () => {
    expect(tokenizeInline("partial **bold not yet")).toEqual([
      { type: "text", value: "partial **bold not yet" },
    ]);
  });

  it("does not span a newline", () => {
    expect(tokenizeInline("**start\nend**")).toEqual([
      { type: "text", value: "**start\nend**" },
    ]);
  });
});
