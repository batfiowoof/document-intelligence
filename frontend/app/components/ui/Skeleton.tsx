import { cn } from "./cn";

/** Placeholder block shown while content loads (>300ms operations). */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      className={cn("animate-pulse rounded-md bg-surface-muted", className)}
      aria-hidden
    />
  );
}
