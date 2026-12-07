// DOM helpers that never parse HTML: chain data is written by strangers, so it is set as text.
import { EXPLORER } from "./chain";
import { isAddress, isTxHash } from "./verify";

type Child = Node | string | number | null | undefined | false;

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on") || k === "href" || k === "src" || k === "style") {
      throw new Error(`refusing attribute ${k}; use link() for links`);
    }
    node.setAttribute(k, v);
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    node.append(typeof c === "string" || typeof c === "number" ? String(c) : c);
  }
  return node;
}

/** A link to the block explorer, built only from a validated hash or address. */
export function explorerLink(kind: "tx" | "address", value: string, label?: string): Node {
  const valid = kind === "tx" ? isTxHash(value) : isAddress(value);
  if (!valid) return document.createTextNode(label ?? "—");
  const a = document.createElement("a");
  a.href = `${EXPLORER}/${kind}/${value}`;
  a.rel = "noopener noreferrer";
  a.target = "_blank";
  a.className = "mono";
  a.textContent = label ?? short(value);
  return a;
}

export function short(value: string): string {
  return value.length > 14 ? `${value.slice(0, 8)}…${value.slice(-4)}` : value;
}

export function pct(x: number): string {
  return `${Math.round(x * 100)}%`;
}
