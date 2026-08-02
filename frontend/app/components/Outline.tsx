"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ChevronDown, ChevronRight, List } from "lucide-react";
import { getDocumentOutline, type SectionNode } from "@/app/lib/api";
import { useUIStore } from "@/app/lib/stores/uiStore";
import { Skeleton } from "@/app/components/ui/Skeleton";
import { cn } from "@/app/components/ui/cn";

/** Deepest section whose range contains `offset`, or null.
 *
 * Exported for unit testing. Sections nest, so several match an offset; the
 * deepest one is the meaningful answer ("Parental Leave", not "Benefits").
 */
export function activeSectionId(
  nodes: SectionNode[],
  offset: number | null,
): string | null {
  if (offset === null) return null;
  let found: string | null = null;
  const walk = (list: SectionNode[]) => {
    for (const n of list) {
      if (offset >= n.char_start && offset < n.char_end) {
        found = n.id;
        walk(n.children);
        return;
      }
    }
  };
  walk(nodes);
  return found;
}

/** Ids of every ancestor of `id`, so the tree can auto-open to the active node. */
function ancestorsOf(nodes: SectionNode[], id: string | null): string[] {
  if (!id) return [];
  const path: string[] = [];
  const walk = (list: SectionNode[], trail: string[]): boolean => {
    for (const n of list) {
      if (n.id === id) {
        path.push(...trail);
        return true;
      }
      if (walk(n.children, [...trail, n.id])) return true;
    }
    return false;
  };
  walk(nodes, []);
  return path;
}

function OutlineRow({
  node,
  depth,
  activeId,
  open,
  onToggle,
  onSelect,
}: {
  node: SectionNode;
  depth: number;
  activeId: string | null;
  open: Set<string>;
  onToggle: (id: string) => void;
  onSelect: (n: SectionNode) => void;
}) {
  const t = useTranslations("outline");
  const reduce = useReducedMotion();
  const hasChildren = node.children.length > 0;
  const isOpen = open.has(node.id);
  const isActive = activeId === node.id;

  return (
    <li>
      <div
        className={cn(
          "group flex items-stretch rounded-md",
          isActive && "bg-accent/10",
        )}
      >
        {/* Disclosure and jump are separate controls: expanding a chapter to see
            its subsections shouldn't also navigate away from what you're reading. */}
        {hasChildren ? (
          <button
            type="button"
            onClick={() => onToggle(node.id)}
            aria-expanded={isOpen}
            aria-label={
              isOpen
                ? t("collapse", { title: node.title })
                : t("expand", { title: node.title })
            }
            className="flex w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
            style={{ marginLeft: depth * 12 }}
          >
            {isOpen ? (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" aria-hidden />
            )}
          </button>
        ) : (
          // Keeps leaf titles aligned with their siblings' text, not their chevrons.
          <span
            className="w-6 shrink-0"
            style={{ marginLeft: depth * 12 }}
            aria-hidden
          />
        )}
        <button
          type="button"
          onClick={() => onSelect(node)}
          aria-current={isActive ? "location" : undefined}
          className={cn(
            "min-w-0 flex-1 rounded-md px-1.5 py-1.5 text-left text-xs leading-snug transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent",
            // Depth is also encoded by indentation and weight, so the active
            // state never depends on colour alone.
            isActive
              ? "font-medium text-accent"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {node.title}
        </button>
      </div>
      {hasChildren && (
        <AnimatePresence initial={false}>
          {isOpen && (
            <motion.ul
              // Height animates via a transform-free grid trick would be ideal,
              // but height:auto on a short list is cheap and avoids clipping the
              // focus ring. Opacity + height only; no layout-affecting transform.
              initial={reduce ? false : { height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={reduce ? { opacity: 0 } : { height: 0, opacity: 0 }}
              transition={{ duration: reduce ? 0 : 0.18, ease: "easeOut" }}
              className="overflow-hidden"
            >
              {node.children.map((child) => (
                <OutlineRow
                  key={child.id}
                  node={child}
                  depth={depth + 1}
                  activeId={activeId}
                  open={open}
                  onToggle={onToggle}
                  onSelect={onSelect}
                />
              ))}
            </motion.ul>
          )}
        </AnimatePresence>
      )}
    </li>
  );
}

/**
 * The document's chapter tree, in the source viewer.
 *
 * Renders nothing at all when the document has no sections (flat chunk strategy,
 * or ingested before migration 0013) — an empty outline panel would be noise.
 */
export function Outline({ documentId }: { documentId: string }) {
  const t = useTranslations("outline");
  const reduce = useReducedMotion();
  const highlight = useUIStore((s) => s.source?.highlight ?? null);
  const openSection = useUIStore((s) => s.openSection);

  // The document id is stored alongside the nodes rather than kept in a separate
  // `loading` flag, so switching documents can't briefly show the previous
  // document's outline and the fetch effect needs no synchronous setState.
  const [loaded, setLoaded] = useState<{
    id: string;
    nodes: SectionNode[];
  } | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [syncedTo, setSyncedTo] = useState<string | null>(null);

  const nodes = loaded?.id === documentId ? loaded.nodes : null;

  useEffect(() => {
    let cancelled = false;
    getDocumentOutline(documentId)
      .then((n) => {
        if (!cancelled) setLoaded({ id: documentId, nodes: n });
      })
      // An outline is an enhancement — a failure leaves the viewer usable, so it
      // resolves to "no outline" rather than surfacing an error.
      .catch(() => {
        if (!cancelled) setLoaded({ id: documentId, nodes: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [documentId]);

  const activeId = useMemo(
    () => activeSectionId(nodes ?? [], highlight?.charStart ?? null),
    [nodes, highlight?.charStart],
  );

  // Follow the reader: opening a citation reveals the chapter it came from and
  // opens the panel, so where you are in the document is visible without a click.
  // Adjusted during render (the React-recommended alternative to an effect for
  // "reset some state when a prop changes"); `syncedTo` makes it fire once per
  // new active section, so the user can still collapse the panel afterwards.
  if (nodes && activeId && activeId !== syncedTo) {
    setSyncedTo(activeId);
    setOpen((prev) => {
      const next = new Set(prev);
      for (const id of ancestorsOf(nodes, activeId)) next.add(id);
      return next;
    });
    setPanelOpen(true);
  }

  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (nodes === null) {
    return (
      <div className="border-b border-border px-4 py-2">
        <Skeleton className="h-3 w-24" />
      </div>
    );
  }
  if (nodes.length === 0) return null;

  return (
    <div className="border-b border-border bg-surface-muted/40">
      <button
        type="button"
        onClick={() => setPanelOpen((v) => !v)}
        aria-expanded={panelOpen}
        className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
      >
        <List className="h-3.5 w-3.5 text-accent" aria-hidden />
        <span className="flex-1">{t("title")}</span>
        <ChevronDown
          className={cn(
            "h-4 w-4 transition-transform duration-200",
            panelOpen && "rotate-180",
          )}
          aria-hidden
        />
      </button>
      <AnimatePresence initial={false}>
        {panelOpen && (
          <motion.div
            initial={reduce ? false : { height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={reduce ? { opacity: 0 } : { height: 0, opacity: 0 }}
            transition={{ duration: reduce ? 0 : 0.2, ease: "easeOut" }}
            className="overflow-hidden"
          >
            <nav aria-label={t("title")} className="max-h-64 overflow-y-auto px-2 pb-2">
              <ul>
                {nodes.map((n) => (
                  <OutlineRow
                    key={n.id}
                    node={n}
                    depth={0}
                    activeId={activeId}
                    open={open}
                    onToggle={toggle}
                    onSelect={(s) => openSection(documentId, s)}
                  />
                ))}
              </ul>
            </nav>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
