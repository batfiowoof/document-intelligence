"use client";

import { useCallback, type PointerEvent as ReactPointerEvent } from "react";
import { useTranslations } from "next-intl";

const MIN = 0.2;
const MAX = 0.8;
const STEP = 0.02;

/**
 * Vertical drag handle that sits between the chat and viewer grid tracks (lg+
 * only). Reports a 0.2–0.8 split ratio for the chat pane. Pointer-drag plus
 * arrow-key support for accessibility.
 */
export function ResizeHandle({
  ratio,
  onRatio,
  /** Live geometry of the resizable region (chat + handle + viewer). */
  getRegion,
}: {
  ratio: number;
  onRatio: (ratio: number) => void;
  getRegion: () => { left: number; width: number } | null;
}) {
  const t = useTranslations("nav");
  const onPointerDown = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      const handle = e.currentTarget;
      handle.setPointerCapture(e.pointerId);
      const prevUserSelect = document.body.style.userSelect;
      document.body.style.userSelect = "none";

      const move = (ev: PointerEvent) => {
        const region = getRegion();
        if (!region || region.width === 0) return;
        const raw = (ev.clientX - region.left) / region.width;
        onRatio(Math.min(MAX, Math.max(MIN, raw)));
      };
      const up = (ev: PointerEvent) => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        document.body.style.userSelect = prevUserSelect;
        try {
          handle.releasePointerCapture(ev.pointerId);
        } catch {
          /* pointer already released */
        }
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    },
    [onRatio, getRegion],
  );

  const onKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        onRatio(Math.max(MIN, ratio - STEP));
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        onRatio(Math.min(MAX, ratio + STEP));
      }
    },
    [onRatio, ratio],
  );

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={t("resizePanes")}
      aria-valuenow={Math.round(ratio * 100)}
      aria-valuemin={Math.round(MIN * 100)}
      aria-valuemax={Math.round(MAX * 100)}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      className="group hidden cursor-col-resize touch-none items-stretch justify-center border-l border-border bg-border/40 transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none lg:flex"
    >
      {/* Thin grab affordance, widened hit area via the 6px track itself. */}
      <span
        aria-hidden
        className="my-auto h-8 w-0.5 rounded-full bg-muted-foreground/40 transition-colors group-hover:bg-accent-foreground group-focus-visible:bg-accent-foreground"
      />
    </div>
  );
}
