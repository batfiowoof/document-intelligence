import { Loader2 } from "lucide-react";
import { cn } from "./cn";

/** Indeterminate loading spinner. Decorative by default (aria-hidden). */
export function Spinner({ className }: { className?: string }) {
  return (
    <Loader2 className={cn("h-4 w-4 animate-spin", className)} aria-hidden />
  );
}
