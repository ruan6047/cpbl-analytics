"use client";

import React, { useState, useEffect, useRef, useId, useCallback } from "react";
import { createPortal } from "react-dom";

export type TooltipProps = {
  content: React.ReactNode;
  children: React.ReactElement;
  placement?: "top" | "bottom";
  delayIn?: number; // in milliseconds
  suppressUnderline?: boolean; // suppress default dotted underline styles
  interactive?: boolean; // whether popover content is interactive
  decorative?: boolean; // trigger is purely decorative: don't steal focus / don't re-announce
  describe?: boolean; // 內容常駐成觸發元素的描述：螢幕閱讀器聚焦就讀得到，不必等提示打開（InfoDot，#498）
};

/**
 * 這次點擊是否算觸控（觸控＝點一下切換；滑鼠由移入／移出控制，點擊不切換）。
 *
 * ⛔ 不能只看 `click.pointerType`：iOS Safari（iPhone 16e／iOS 26.3 實測，#300）點擊序列是
 * `touchstart`→`pointerup(touch)`→`mousedown`→`click(pointerType="mouse")`，只看 click 會讓
 * iOS 永遠不切換——「點一下出現」只是靠 focus，「再點同一個」收不起來。所以觸發元素先記下
 * 最近一次 pointer／touch 類型（`recorded`），有記錄就以它為準。
 * ⛔ 也不得改成「任何 click 都切換」：桌機滑鼠移入已出現，點一下會把它關掉（桌機退化）。
 * 沒有記錄時沿用原判斷：click 為 touch，或事件根本沒有 pointerType（舊瀏覽器的 MouseEvent）。
 */
export function isTouchActivation(recorded: string | null, clickPointerType: string | undefined): boolean {
  if (recorded != null) return recorded === "touch";
  return clickPointerType === "touch" || clickPointerType === undefined;
}

/**
 * 觸控點擊時要不要收起：只有「這一下觸控開始前就已打開」才收（＝再點同一個）。
 *
 * ⛔ 不能只看 click 當下是否打開：同一下觸控裡 hover／focus 會先呼叫 showTooltip，`delayIn=0` 時
 * （能力值雷達軸名）click 到達前就已打開，只看當下會把「這一下才打開的」立刻收掉（iOS Safari 實測，#300 R7）。
 * 沒有觸控開始的記錄時沿用原行為（看當下是否打開）。
 */
export function shouldCloseOnTouch(openAtTouchStart: boolean | null, visibleNow: boolean): boolean {
  return openAtTouchStart ?? visibleNow;
}

/**
 * 這次 click 是否由鍵盤（Enter／Space）觸發：瀏覽器對鍵盤 click 給 `detail === 0`，且前面沒有 pointer 記錄。
 *
 * 聚焦時提示已自動打開，Esc 收起後按 Enter／Space 要能再打開（#498）；只負責打開，收起仍由 Esc／移開焦點處理，
 * 避免本身有動作的按鈕或連結被按下時提示跟著閃一下。
 */
export function isKeyboardActivation(recorded: string | null, clickDetail: number): boolean {
  return recorded == null && clickDetail === 0;
}

/**
 * 提示要 portal 到哪裡（#467 Q1）：觸發元素在開啟中的 `<dialog>` 內 ⇒ 該 dialog；否則 body。
 *
 * `showModal()` 開的 dialog 在 top layer、其外的內容 inert：portal 到 body 的提示會被畫在 dialog 底下而且點不到。
 * 放進 dialog 後仍是 `position: fixed`，dialog 不帶 transform／filter，containing block 仍是 viewport，
 * 定位計算（getBoundingClientRect）不必改。
 */
export function tooltipPortalTarget(trigger: Element | null, body: HTMLElement): HTMLElement {
  return (trigger?.closest("dialog[open]") as HTMLElement | null) ?? body;
}

export function Tooltip({
  content,
  children,
  placement = "top",
  delayIn = 150,
  suppressUnderline = false,
  interactive = false,
  decorative = false,
  describe = false,
}: TooltipProps) {
  const [isVisible, setIsVisible] = useState(false);
  const [isExiting, setIsExiting] = useState(false);
  const [isMounted, setIsMounted] = useState(false);
  const [coords, setCoords] = useState({ top: 0, left: 0 });
  const [isCalculated, setIsCalculated] = useState(false);
  const [actualPlacement, setActualPlacement] = useState<"top" | "bottom">("top");
  const [portalTarget, setPortalTarget] = useState<HTMLElement | null>(null); // 見 tooltipPortalTarget（顯示當下決定）

  const id = useId();
  const triggerRef = useRef<HTMLElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  const hideTimerRef = useRef<NodeJS.Timeout | null>(null);
  const lastPointerRef = useRef<string | null>(null); // 觸發元素上最近一次 pointer／touch 類型（見 isTouchActivation）
  const openAtTouchStartRef = useRef<boolean | null>(null); // 觸控開始時是否已打開（見 shouldCloseOnTouch）

  useEffect(() => {
    setIsMounted(true);
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      if (hideTimerRef.current) clearTimeout(hideTimerRef.current);
    };
  }, []);

  const updatePosition = useCallback(() => {
    if (!triggerRef.current || !tooltipRef.current) return;
    const triggerRect = triggerRef.current.getBoundingClientRect();
    const tooltipRect = tooltipRef.current.getBoundingClientRect();

    const offset = 8; // gap between trigger and tooltip
    let top = 0;
    let left = 0;
    let placementToUse = placement;

    if (placementToUse === "top") {
      top = triggerRect.top - tooltipRect.height - offset;
      if (top < 8) {
        // Collides with top of viewport -> flip to bottom
        top = triggerRect.bottom + offset;
        placementToUse = "bottom";
      }
    } else {
      top = triggerRect.bottom + offset;
      if (top + tooltipRect.height > window.innerHeight - 8) {
        // Collides with bottom of viewport -> flip to top
        top = triggerRect.top - tooltipRect.height - offset;
        placementToUse = "top";
      }
    }

    // Horizontal centering
    left = triggerRect.left + (triggerRect.width - tooltipRect.width) / 2;

    // Bounds checking (RWD protection for 375px)
    const margin = 16;
    if (left < margin) {
      left = margin;
    }
    const maxLeft = window.innerWidth - tooltipRect.width - margin;
    if (left > maxLeft) {
      left = maxLeft;
    }

    setCoords({ top, left });
    setActualPlacement(placementToUse);
  }, [placement]);

  useEffect(() => {
    if (isVisible) {
      updatePosition();
      setIsCalculated(true);

      const handleResize = () => {
        updatePosition();
      };

      const handleKeyDown = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          startExitTransition();
        }
      };

      const handleClickOutside = (e: MouseEvent | TouchEvent) => {
        if (
          triggerRef.current &&
          !triggerRef.current.contains(e.target as Node) &&
          tooltipRef.current &&
          !tooltipRef.current.contains(e.target as Node)
        ) {
          startExitTransition();
        }
      };

      const handleScroll = () => {
        startExitTransition();
      };

      window.addEventListener("resize", handleResize);
      window.addEventListener("keydown", handleKeyDown);
      document.addEventListener("mousedown", handleClickOutside);
      document.addEventListener("touchstart", handleClickOutside);
      window.addEventListener("scroll", handleScroll, { passive: true });

      return () => {
        window.removeEventListener("resize", handleResize);
        window.removeEventListener("keydown", handleKeyDown);
        document.removeEventListener("mousedown", handleClickOutside);
        document.removeEventListener("touchstart", handleClickOutside);
        window.removeEventListener("scroll", handleScroll);
        setIsCalculated(false);
      };
    }
  }, [isVisible, updatePosition]);

  const showTooltip = () => {
    if (timerRef.current) clearTimeout(timerRef.current);
    if (hideTimerRef.current) clearTimeout(hideTimerRef.current);
    setPortalTarget(tooltipPortalTarget(triggerRef.current, document.body));

    if (isExiting) {
      setIsExiting(false);
      setIsVisible(true);
      return;
    }

    timerRef.current = setTimeout(() => {
      setIsVisible(true);
      setIsExiting(false);
    }, delayIn);
  };

  const startExitTransition = () => {
    if (timerRef.current) clearTimeout(timerRef.current);
    if (hideTimerRef.current) clearTimeout(hideTimerRef.current);

    setIsExiting(true);
    timerRef.current = setTimeout(() => {
      setIsVisible(false);
      setIsExiting(false);
    }, 150); // 150ms exit fade animation
  };

  const handleTriggerMouseLeave = () => {
    if (timerRef.current) clearTimeout(timerRef.current);

    if (interactive) {
      if (hideTimerRef.current) clearTimeout(hideTimerRef.current);
      hideTimerRef.current = setTimeout(() => {
        startExitTransition();
      }, 100);
    } else {
      startExitTransition();
    }
  };

  const handleTooltipMouseEnter = () => {
    if (interactive && hideTimerRef.current) {
      clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  };

  const handleTooltipMouseLeave = () => {
    if (interactive) {
      if (hideTimerRef.current) clearTimeout(hideTimerRef.current);
      hideTimerRef.current = setTimeout(() => {
        startExitTransition();
      }, 100);
    }
  };

  const handleToggle = (e: React.MouseEvent) => {
    // Prevent hover states and touch states from overlapping on mobile
    const nativeEvent = e.nativeEvent as any;
    const recorded = lastPointerRef.current;
    const openAtTouchStart = openAtTouchStartRef.current;
    lastPointerRef.current = null;
    openAtTouchStartRef.current = null;
    if (isTouchActivation(recorded, "pointerType" in nativeEvent ? nativeEvent.pointerType : undefined)) {
      e.preventDefault();
      if (shouldCloseOnTouch(openAtTouchStart, isVisible && !isExiting)) {
        startExitTransition();
      } else {
        showTooltip();
      }
    } else if (isKeyboardActivation(recorded, nativeEvent.detail) && (!isVisible || isExiting)) {
      showTooltip();
    }
  };

  const noteTouchStart = () => {
    lastPointerRef.current = "touch";
    openAtTouchStartRef.current = isVisible && !isExiting;
  };
  const recordPointer = (e: React.PointerEvent) => {
    if (e.type === "pointerdown" && e.pointerType === "touch") noteTouchStart();
    else lastPointerRef.current = e.pointerType || null;
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    const target = e.target as HTMLElement;
    const tagName = target.tagName.toLowerCase();
    const isInteractive =
      tagName === "button" ||
      tagName === "a" ||
      tagName === "input" ||
      target.getAttribute("role") === "button";

    if (e.key === "Enter" || e.key === " ") {
      if (!isInteractive) {
        e.preventDefault();
        if (isVisible && !isExiting) {
          startExitTransition();
        } else {
          showTooltip();
        }
      }
    }
  };

  const handleBlur = (e: React.FocusEvent) => {
    const nextActive = e.relatedTarget as Node;
    if (tooltipRef.current && tooltipRef.current.contains(nextActive)) {
      return;
    }

    if (interactive) {
      if (hideTimerRef.current) clearTimeout(hideTimerRef.current);
      hideTimerRef.current = setTimeout(() => {
        startExitTransition();
      }, 100);
    } else {
      startExitTransition();
    }
  };

  const handleTooltipBlur = (e: React.FocusEvent) => {
    const nextActive = e.relatedTarget as Node;
    if (
      (triggerRef.current && triggerRef.current.contains(nextActive)) ||
      (tooltipRef.current && tooltipRef.current.contains(nextActive))
    ) {
      return;
    }

    startExitTransition();
  };

  const composeEventHandlers = <E extends React.SyntheticEvent>(
    theirHandler?: (event: E) => void,
    ourHandler?: (event: E) => void
  ) => {
    return (event: E) => {
      theirHandler?.(event);
      if (!event.defaultPrevented) {
        ourHandler?.(event);
      }
    };
  };

  const child = React.Children.only(children) as React.ReactElement<any>;
  const underlineClasses = suppressUnderline
    ? ""
    : "cursor-help border-b border-dotted border-muted/60";

  // Check if the child has any accessible name.
  const hasAccessibleName =
    child.props["aria-label"] ||
    child.props["aria-labelledby"] ||
    (typeof child.props.children === "string" && child.props.children.trim().length > 0);

  // 只在子元素真的沒有可及名稱時才放進這個 key（曾是真實 bug，2026-07-28
  // UX-TEAM-HOTZONE1 需求方實測發現）：`React.cloneElement` 的 config 只要
  // **存在** 某個 key（即使值是 `undefined`）就會覆蓋子元素原本的該 prop，
  // 不是「省略未提供的 key、falls back 保留原值」。舊寫法 `"aria-label":
  // decorative || hasAccessibleName ? undefined : "顯示說明"` 永遠帶著這個
  // key，於是子元素明明自己設了 `aria-label`（因而讓 hasAccessibleName 為
  // true）時，反而被這個 `undefined` 蓋掉——呼叫端等於白寫了 aria-label。
  const triggerProps: Record<string, unknown> = {
    ref: triggerRef,
    // describe：描述常駐，指到下方看不到的同一段內容；不再疊加提示的 id，免得同樣的話讀兩次。
    "aria-describedby": describe ? `${id}-desc` : isVisible && !decorative ? id : undefined,
    "aria-hidden": decorative ? true : undefined,
    // Decorative triggers must not enter the tab order nor re-announce content.
    tabIndex: decorative ? child.props.tabIndex : (child.props.tabIndex ?? 0),
    className: `${child.props.className ?? ""} ${underlineClasses}`.trim() || undefined,
    onMouseEnter: composeEventHandlers(child.props.onMouseEnter, showTooltip),
    onMouseLeave: composeEventHandlers(child.props.onMouseLeave, handleTriggerMouseLeave),
    onFocus: composeEventHandlers(child.props.onFocus, showTooltip),
    onBlur: composeEventHandlers(child.props.onBlur, handleBlur),
    onPointerDown: composeEventHandlers(child.props.onPointerDown, recordPointer),
    onPointerUp: composeEventHandlers(child.props.onPointerUp, recordPointer),
    onTouchStart: composeEventHandlers(child.props.onTouchStart, noteTouchStart),
    onClick: composeEventHandlers(child.props.onClick, handleToggle),
    onKeyDown: composeEventHandlers(child.props.onKeyDown, handleKeyDown),
  };
  if (!decorative && !hasAccessibleName) {
    triggerProps["aria-label"] = "顯示說明";
  }

  const trigger = React.cloneElement(child, triggerProps);

  return (
    <>
      {trigger}
      {/* 用 hidden 而不是 sr-only：不讓整段說明混進標題文字，也不會在逐行朗讀時多讀一次 */}
      {describe && <span hidden id={`${id}-desc`}>{content}</span>}
      {isMounted &&
        isVisible &&
        createPortal(
          <div
            ref={tooltipRef}
            id={id}
            role="tooltip"
            style={{
              position: "fixed",
              top: coords.top,
              left: coords.left,
              visibility: isCalculated ? "visible" : "hidden",
            }}
            onMouseEnter={handleTooltipMouseEnter}
            onMouseLeave={handleTooltipMouseLeave}
            onBlur={handleTooltipBlur}
            className={`z-50 max-w-[280px] break-words rounded-lg border border-line bg-ink px-3 py-2 text-xs leading-relaxed text-paper shadow-lg ${
              isExiting ? "animate-fade-out" : "animate-fade-in"
            } ${interactive ? "pointer-events-auto" : "pointer-events-none"}`}
          >
            {content}
          </div>,
          portalTarget ?? document.body
        )}
    </>
  );
}
