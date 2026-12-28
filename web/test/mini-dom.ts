// 測試用的最小 DOM：只夠讓真的 react-dom/client 掛載元件、執行 effect、處理 click。
//
// 為什麼不裝 jsdom：這裡要驗的是「元件實際送出哪些請求」，不需要版面、CSS 或選擇器；`renderToStaticMarkup`
// 不執行 effect，驗不到。⛔ 不是瀏覽器替身：版面、捲動、焦點、鍵盤一律不能拿它當證據。
import { act, createElement, type ReactNode } from "react";

type Listener = (event: unknown) => void;

class MiniNode {
  nodeType: number;
  nodeName: string;
  ownerDocument: unknown = null;
  parentNode: MiniNode | null = null;
  childNodes: MiniNode[] = [];
  data = "";
  attrs = new Map<string, string>();
  style: Record<string, unknown> = { setProperty() {} };
  listeners = new Map<string, Set<Listener>>();
  namespaceURI = "http://www.w3.org/1999/xhtml";
  offsetHeight = 0;
  scrollLeft = 0;
  constructor(type: number, name: string) { this.nodeType = type; this.nodeName = name; }

  get tagName() { return this.nodeName; }
  get nodeValue() { return this.data; }
  set nodeValue(v: string) { this.data = v; }
  get firstChild(): MiniNode | null { return this.childNodes[0] ?? null; }
  get lastChild(): MiniNode | null { return this.childNodes.at(-1) ?? null; }
  get children() { return this.childNodes.filter((n) => n.nodeType === 1); }
  /** `<select>` 受控值：react-dom 逐一設定 option.selected。 */
  get options() { return walk(this).filter((n) => n.nodeName === "OPTION"); }
  get nextSibling(): MiniNode | null {
    const all = this.parentNode?.childNodes ?? [];
    return all[all.indexOf(this) + 1] ?? null;
  }
  get textContent(): string { return this.nodeType === 3 ? this.data : this.childNodes.map((n) => n.textContent).join(""); }
  set textContent(v: string) {
    this.childNodes = [];
    if (v) this.appendChild(Object.assign(new MiniNode(3, "#text"), { data: v, ownerDocument: this.ownerDocument }));
  }
  insertBefore(node: MiniNode, ref: MiniNode | null) {
    node.parentNode?.removeChild(node);
    this.childNodes.splice(ref ? this.childNodes.indexOf(ref) : this.childNodes.length, 0, node);
    node.parentNode = this;
    return node;
  }
  appendChild(node: MiniNode) { return this.insertBefore(node, null); }
  removeChild(node: MiniNode) {
    this.childNodes.splice(this.childNodes.indexOf(node), 1);
    node.parentNode = null;
    return node;
  }
  contains(node: MiniNode | null): boolean {
    for (let n = node; n; n = n.parentNode) if (n === this) return true;
    return false;
  }
  setAttribute(k: string, v: string) { this.attrs.set(k, String(v)); }
  setAttributeNS(_: string, k: string, v: string) { this.setAttribute(k, v); }
  removeAttribute(k: string) { this.attrs.delete(k); }
  getAttribute(k: string) { return this.attrs.get(k) ?? null; }
  hasAttribute(k: string) { return this.attrs.has(k); }
  addEventListener(type: string, fn: Listener, opts?: unknown) {
    const key = `${type}:${opts === true || (opts as { capture?: boolean } | undefined)?.capture === true}`;
    (this.listeners.get(key) ?? this.listeners.set(key, new Set()).get(key)!).add(fn);
  }
  removeEventListener(type: string, fn: Listener) { for (const c of [true, false]) this.listeners.get(`${type}:${c}`)?.delete(fn); }
  getBoundingClientRect() { return { x: 0, y: 0, top: 0, left: 0, right: 800, bottom: 300, width: 800, height: 300 }; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {}
  scrollTo() {}
  scrollIntoView() {}
}

/** 裝上最小 DOM 全域；回傳還原函式。 */
export function installMiniDom(): () => void {
  const make = (type: number, name: string) => Object.assign(new MiniNode(type, name), { ownerDocument: doc });
  const doc = new MiniNode(9, "#document") as MiniNode & Record<string, unknown>;
  const win = Object.assign(new MiniNode(0, "#window"), {
    document: doc, event: undefined, innerWidth: 1440, innerHeight: 900,
    HTMLElement: MiniNode, HTMLIFrameElement: class {}, Element: MiniNode, Node: MiniNode,
    location: { href: "http://localhost/", pathname: "/", search: "", protocol: "http:" },
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    getComputedStyle: () => ({ getPropertyValue: () => "" }),
    requestAnimationFrame: () => 0, cancelAnimationFrame() {}, setTimeout, clearTimeout,
  });
  const html = make(1, "HTML");
  Object.assign(doc, {
    defaultView: win, documentElement: html, body: make(1, "BODY"), activeElement: null, visibilityState: "visible",
    oninput: null, // react-dom 載入時用它判斷支不支援 input 事件
    createElement: (n: string) => make(1, n.toUpperCase()),
    createElementNS: (ns: string, n: string) => Object.assign(make(1, n), { namespaceURI: ns }),
    createTextNode: (d: string) => Object.assign(make(3, "#text"), { data: String(d) }),
    createComment: (d: string) => Object.assign(make(8, "#comment"), { data: String(d) }),
  });
  html.appendChild(doc.body as MiniNode);
  doc.appendChild(html);
  class Observer { observe() {} unobserve() {} disconnect() {} }
  const globals: Record<string, unknown> = {
    window: win, self: win, document: doc, HTMLElement: MiniNode, Element: MiniNode, Node: MiniNode, getComputedStyle: win.getComputedStyle,
    ResizeObserver: Observer, IntersectionObserver: Observer, MutationObserver: Observer,
    requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  const before = Object.keys(globals).map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)] as const);
  for (const [k, v] of Object.entries(globals)) Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
  return () => {
    for (const [k, d] of before) {
      if (d) Object.defineProperty(globalThis, k, d);
      else delete (globalThis as Record<string, unknown>)[k];
    }
  };
}

const walk = (n: MiniNode): MiniNode[] => [n, ...n.childNodes.flatMap(walk)];

/** 等所有已排入的 promise（模擬的 fetch → json → setState → 下一輪 effect）跑完。 */
export const settleEffects = () => act(async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); });

/** 掛載元件；必須先 `installMiniDom()`。 */
export async function mount(element: ReactNode) {
  const { createRoot } = await import("react-dom/client");
  const box = (document as unknown as { createElement(n: string): MiniNode }).createElement("div");
  const root = createRoot(box as unknown as Element);
  const fire = (type: string, target: MiniNode) => act(async () => {
    const event = {
      type, target, srcElement: target, bubbles: true, cancelable: true, button: 0, detail: 1, timeStamp: Date.now(),
      defaultPrevented: false, preventDefault() {}, stopPropagation() {},
    };
    for (const capture of [true, false]) for (const fn of box.listeners.get(`${type}:${capture}`) ?? []) fn(event);
  });
  const render = async (el: ReactNode) => {
    await act(async () => root.render(createElement("div", null, el)));
    await settleEffects();
  };
  await render(element);
  return {
    render,
    text: () => box.textContent,
    /** 朗讀文字（aria-label）清單。 */
    labels: () => walk(box).map((n) => n.getAttribute("aria-label")).filter((v): v is string => v != null),
    /** 點文字完全相符的按鈕；`wait: false` 時不等請求回來。 */
    click: async (label: string, { wait = true } = {}) => {
      const target = walk(box).find((n) => n.nodeName === "BUTTON" && n.textContent === label);
      if (!target) throw new Error(`找不到按鈕「${label}」：${walk(box).filter((n) => n.nodeName === "BUTTON").map((n) => n.textContent).join("、")}`);
      await fire("click", target);
      if (wait) await settleEffects();
    },
    /** 改下拉選單：以其中一個選項的值找到該 `<select>`；值不唯一時再給外層標籤的開頭文字。 */
    select: async (value: string, { wait = true, label = "" } = {}) => {
      const target = walk(box).find((n) => n.nodeName === "SELECT" && n.options.some((o) => o.getAttribute("value") === value)
        && (!label || n.parentNode?.textContent.startsWith(label)));
      if (!target) throw new Error(`找不到有選項「${value}」的下拉選單`);
      await fire("change", Object.assign(target, { value }));
      if (wait) await settleEffects();
    },
    /** 在文字相符的清單選項上按下滑鼠。 */
    press: async (label: string) => {
      const target = walk(box).find((n) => n.nodeName === "LI" && n.textContent === label);
      if (!target) throw new Error(`找不到選項「${label}」：${walk(box).filter((n) => n.nodeName === "LI").map((n) => n.textContent).join("、")}`);
      await fire("mousedown", target);
    },
    /** 在 aria-label 相符的輸入框打字。 */
    type: async (label: string, value: string) => {
      const target = walk(box).find((n) => n.nodeName === "INPUT" && n.getAttribute("aria-label") === label);
      if (!target) throw new Error(`找不到輸入框「${label}」`);
      await fire("input", Object.assign(target, { type: "text", value }));
    },
    unmount: () => act(async () => root.unmount()),
  };
}
