"use client";

import { Fragment } from "react";
import type { Citation } from "@/app/lib/api";
import { planCitations } from "@/app/lib/citations";
import { tokenizeInline } from "@/app/lib/inlineMarkdown";

/**
 * A print-only document for a single answer, used by the "Print / Save as PDF"
 * export action. Hidden on screen (`.print-root { display:none }` in globals.css);
 * when the browser print dialog opens the page is hidden and only this renders,
 * forced to a clean light palette (so explicit colors here are intentional, not
 * the semantic theme tokens — those would flip to dark text-on-white).
 *
 * Numbering reuses `planCitations`, so the printed `[n]` markers and Sources list
 * match exactly what the user saw in the chat.
 */
export function PrintAnswer({
  question,
  answer,
  citations,
}: {
  question: string;
  answer: string;
  citations: Citation[];
}) {
  const { parts, rendered } = planCitations(answer, citations);

  const sources = new Map<number, Citation>();
  for (const { citation, display } of rendered.values()) {
    if (!sources.has(display)) sources.set(display, citation);
  }
  const sourceList = [...sources.entries()].sort((a, b) => a[0] - b[0]);

  return (
    <div className="print-root" aria-hidden>
      <article
        style={{
          maxWidth: "42rem",
          margin: "0 auto",
          padding: "2rem 1.5rem",
          fontFamily: "var(--font-geist-sans), system-ui, sans-serif",
          color: "#0f172a",
          lineHeight: 1.6,
        }}
      >
        {question.trim() && (
          <h1 style={{ fontSize: "1.4rem", fontWeight: 600, margin: "0 0 1rem" }}>
            {question.trim()}
          </h1>
        )}

        <div style={{ fontSize: "0.95rem", whiteSpace: "pre-wrap" }}>
          {parts.map((part, i) => {
            if (i % 2 === 1) {
              const info = rendered.get(i);
              if (!info) return null;
              return (
                <sup
                  key={i}
                  style={{ fontWeight: 700, color: "#4338ca", margin: "0 1px" }}
                >
                  [{info.display}]
                </sup>
              );
            }
            return <Fragment key={i}>{renderInline(part, i)}</Fragment>;
          })}
        </div>

        {sourceList.length > 0 && (
          <section style={{ marginTop: "1.75rem" }}>
            <h2
              style={{
                fontSize: "0.8rem",
                fontWeight: 700,
                textTransform: "uppercase",
                letterSpacing: "0.05em",
                color: "#64748b",
                borderTop: "1px solid #e2e8f0",
                paddingTop: "0.75rem",
                margin: "0 0 0.75rem",
              }}
            >
              Sources
            </h2>
            <ol style={{ margin: 0, padding: 0, listStyle: "none" }}>
              {sourceList.map(([display, c]) => {
                const quote = (c.snippet?.trim() || c.content?.trim() || "").replace(
                  /\s*\n+\s*/g,
                  " ",
                );
                return (
                  <li key={display} style={{ marginBottom: "0.6rem", fontSize: "0.85rem" }}>
                    <span style={{ fontWeight: 700, color: "#4338ca" }}>
                      [{display}]
                    </span>{" "}
                    <span style={{ fontWeight: 600 }}>{c.filename}</span>
                    <span style={{ color: "#64748b" }}> — p. {c.page}</span>
                    {quote && (
                      <div
                        style={{
                          marginTop: "0.2rem",
                          paddingLeft: "0.75rem",
                          borderLeft: "2px solid #e2e8f0",
                          color: "#475569",
                          fontFamily: "var(--font-geist-mono), monospace",
                          fontSize: "0.8rem",
                        }}
                      >
                        {quote}
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
          </section>
        )}
      </article>
    </div>
  );
}

/** Inline markdown (bold/italic/code) for a text run — non-interactive, fixed
 *  light-palette styling for the printed page. */
function renderInline(text: string, keyBase: number) {
  return tokenizeInline(text).map((tok, j) => {
    const key = `${keyBase}-${j}`;
    if (tok.type === "bold")
      return (
        <strong key={key} style={{ fontWeight: 600 }}>
          {tok.value}
        </strong>
      );
    if (tok.type === "italic") return <em key={key}>{tok.value}</em>;
    if (tok.type === "code")
      return (
        <code
          key={key}
          style={{
            fontFamily: "var(--font-geist-mono), monospace",
            background: "#f1f5f9",
            padding: "0.05rem 0.25rem",
            borderRadius: "0.2rem",
            fontSize: "0.85em",
          }}
        >
          {tok.value}
        </code>
      );
    return <Fragment key={key}>{tok.value}</Fragment>;
  });
}
