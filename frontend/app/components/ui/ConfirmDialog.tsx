"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { Button } from "./Button";

interface ConfirmOptions {
  title: string;
  message?: string;
  confirmLabel: string;
  cancelLabel: string;
  /** "danger" renders a destructive confirm button (the default action style). */
  variant?: "danger" | "primary";
}

interface PendingConfirm extends ConfirmOptions {
  resolve: (ok: boolean) => void;
}

const ConfirmContext = createContext<
  ((opts: ConfirmOptions) => Promise<boolean>) | null
>(null);

/** Open a centered confirm modal; resolves true on confirm, false otherwise.
 * Must be used within <ConfirmProvider>. */
export function useConfirm() {
  const ctx = useContext(ConfirmContext);
  if (!ctx) throw new Error("useConfirm must be used within a ConfirmProvider");
  return ctx;
}

export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const [pending, setPending] = useState<PendingConfirm | null>(null);
  const reduceMotion = useReducedMotion();
  const cancelRef = useRef<HTMLButtonElement>(null);
  // Element to restore focus to after the dialog closes (the trigger).
  const triggerRef = useRef<Element | null>(null);
  const titleId = useId();
  const descId = useId();

  const confirm = useCallback(
    (opts: ConfirmOptions) =>
      new Promise<boolean>((resolve) => {
        triggerRef.current = document.activeElement;
        setPending({ ...opts, resolve });
      }),
    [],
  );

  const close = useCallback(
    (ok: boolean) => {
      setPending((p) => {
        p?.resolve(ok);
        return null;
      });
      // Restore focus to whatever opened the dialog.
      if (triggerRef.current instanceof HTMLElement) triggerRef.current.focus();
    },
    [],
  );

  // Focus the Cancel button on open (safe default for a destructive action) and
  // wire Escape to cancel.
  useEffect(() => {
    if (!pending) return;
    cancelRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pending, close]);

  const value = useMemo(() => confirm, [confirm]);

  return (
    <ConfirmContext.Provider value={value}>
      {children}
      <AnimatePresence>
        {pending && (
          <div className="fixed inset-0 z-[1100] flex items-center justify-center p-4">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18 }}
              onClick={() => close(false)}
              className="absolute inset-0 bg-black/50"
              aria-hidden
            />
            <motion.div
              role="dialog"
              aria-modal="true"
              aria-labelledby={titleId}
              aria-describedby={pending.message ? descId : undefined}
              initial={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.96, y: 8 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.96 }}
              transition={{ duration: 0.18, ease: "easeOut" }}
              className="relative w-full max-w-md rounded-2xl border border-border bg-surface p-6 shadow-xl"
            >
              <h2
                id={titleId}
                className="text-base font-semibold text-foreground"
              >
                {pending.title}
              </h2>
              {pending.message && (
                <p id={descId} className="mt-2 text-sm text-muted-foreground">
                  {pending.message}
                </p>
              )}
              <div className="mt-6 flex justify-end gap-2">
                <Button
                  ref={cancelRef}
                  variant="secondary"
                  size="sm"
                  onClick={() => close(false)}
                >
                  {pending.cancelLabel}
                </Button>
                <Button
                  variant={pending.variant === "primary" ? "primary" : "danger"}
                  size="sm"
                  onClick={() => close(true)}
                >
                  {pending.confirmLabel}
                </Button>
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </ConfirmContext.Provider>
  );
}
