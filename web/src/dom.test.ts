// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { explorerLink, h, short } from "./dom";

const HOSTILE = `<img src=x onerror="alert(1)"><script>alert(2)</script>`;
const TX = `0x${"ab".repeat(32)}`;
const ADDR = "0xb0e0b220e31eb701b358026be8559953d39151d8";

describe("h", () => {
  it("refuses event handlers, URL attributes and style, in any case", () => {
    for (const k of ["onclick", "onClick", "ONERROR", "href", "HREF", "src", "srcset", "srcdoc", "style", "Style",
      "action", "formaction", "xlink:href", "poster", "data", "background", "ping"]) {
      expect(() => h("div", { [k]: "javascript:alert(1)" }), k).toThrow(/refusing attribute/);
    }
  });

  it("allows plain attributes and keeps hostile values as inert attribute text", () => {
    const el = h("td", { class: HOSTILE, title: '"><script>x</script>' });
    expect(el.getAttribute("class")).toBe(HOSTILE);
    expect(el.attributes).toHaveLength(2);
    expect(el.children).toHaveLength(0);
  });

  it("appends strings as text nodes, never markup", () => {
    const el = h("p", {}, HOSTILE, 5, null, false, undefined, h("b", {}, HOSTILE));
    expect(el.querySelector("img, script")).toBeNull();
    expect(el.textContent).toBe(`${HOSTILE}5${HOSTILE}`);
    expect([...el.childNodes].map((n) => n.nodeType)).toEqual([3, 3, 1]);
  });
});

describe("explorerLink", () => {
  it("links only to the explorer for a valid hash or address", () => {
    const tx = explorerLink("tx", TX) as HTMLAnchorElement;
    expect(tx.href).toBe(`https://sepolia.basescan.org/tx/${TX}`);
    expect(tx.rel).toBe("noopener noreferrer");
    expect(tx.textContent).toBe(short(TX));
    const addr = explorerLink("address", ADDR, HOSTILE) as HTMLAnchorElement;
    expect(addr.href).toBe(`https://sepolia.basescan.org/address/${ADDR}`);
    expect(addr.textContent).toBe(HOSTILE);
    expect(addr.querySelector("*")).toBeNull();
  });

  it("falls back to text for anything else", () => {
    for (const [kind, value] of [
      ["tx", "javascript:alert(1)"], ["tx", `//evil.example/${TX}`], ["tx", `${TX}/../../x`], ["tx", ADDR],
      ["address", TX], ["address", `data:text/html,${ADDR}`], ["address", `${ADDR}?x=1`], ["address", ` ${ADDR}`],
      ["tx", `${TX}\n`], ["address", ""],
    ] as const) {
      const node = explorerLink(kind, value, HOSTILE);
      expect(node.nodeType, value).toBe(Node.TEXT_NODE);
      expect(node.textContent).toBe(HOSTILE);
    }
    expect(explorerLink("tx", "nope").textContent).toBe("—");
  });
});
