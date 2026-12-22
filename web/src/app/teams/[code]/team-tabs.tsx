"use client";

import { useState, type ReactNode } from "react";
import { HierarchicalTabs, TabPanel, type HierarchicalTabGroup } from "@/components/hierarchical-tabs";
import { StickyNavBar } from "@/components/sticky-nav-bar";
import { YearSelect } from "@/components/year-select";
import { SourceUnavailable } from "@/components/ui";
import { TeamScopeOverview } from "./scope-overview";
import type { TeamSplitScope } from "@/lib/api";

type ScopeKey = "full" | "first" | "second";
const HALF_LABEL: Record<string, string> = { full: "全年", first: "上半季", second: "下半季" };

// content=null 保留給賽季佔位（value=SEASON_GROUP）：其內容由 TeamTabs 自行組裝。
export type TeamGroup = { value: string; label: string; content: ReactNode | null };

/**
 * 球隊頁一體式導覽（UX-TEAM-SPLIT-SCOPE1；比照球員頁 PlayerNavigation 的 §4.3 canonical）。
 *
 * 頂層群組順序由 page.tsx 的 `groups` 決定（現為 近日焦點／賽季／現役陣容／歷屆成員／隊史，
 * **落地預設＝第一個群組「近日焦點」**）；其中 value="season" 的佔位群組由本元件接手渲染，
 * 展開子頁籤 全年/上半季/下半季（半季軸，client 即時切換，驅動攻守概覽）。年度軸＝controls 的
 * YearSelect（URL `?year=`，僅賽季顯示；當季無參數）。導覽與正式版同列
 * （`HierarchicalTabs`：群組 → 半季子頁籤 → 其他群組 → 右側年度；#220 需求方裁定 issuecomment-5946305065），
 * 內容接同色 `TabPanel`。⛔ 不要把半季／年度移進面板（#220 曾如此，需求方指為未收齊）。切年度→server 重抓該年
 * 全部賽季區塊資料並 remount。半季只影響攻守概覽；主力選手/對戰/戰績分項隨年度不隨半季
 * （官方個人與特殊戰績無上下半季，見卡片決策）。
 */
export const SEASON_GROUP = "season";

export function TeamTabs({ code, teamN, scopes, der, seasonSupporting, groups, year, years, currentYear, landOnSeason,
  scopesUnavailable = false, derUnavailable = false }: {
  code: string;
  teamN: number;
  scopes: TeamSplitScope[];
  der?: { value: string; rank: number | null } | null;
  /** #441：攻守概覽（team-split）來源暫時無法取得；賽季頁籤其餘區塊照常。 */
  scopesUnavailable?: boolean;
  derUnavailable?: boolean;
  seasonSupporting: ReactNode;
  groups: TeamGroup[];
  year: number;
  years: number[];
  /** 本季；戰績取不到時為 null（此時 years 也是空的，選單不顯示）。 */
  currentYear: number | null;
  /** 帶 `?year=` 進站（含切年度導頁）時直接落在賽季，否則落地預設＝第一個群組（近日焦點）。 */
  landOnSeason?: boolean;
}) {
  const [activeGroup, setActiveGroup] = useState<string>(
    landOnSeason && groups.some((g) => g.value === SEASON_GROUP) ? SEASON_GROUP : (groups[0]?.value ?? SEASON_GROUP));
  const [activeHalf, setActiveHalf] = useState<ScopeKey>("full");

  // 賽季子頁籤：僅有完成場的半季可選（未就緒半季退化）；只剩全年則不顯示子頁籤。
  const halves = scopes.filter((s) => s.available || s.key === "full");
  const seasonItems = halves.length > 1
    ? halves.map((s) => ({ value: s.key, label: HALF_LABEL[s.key] ?? s.label }))
    : [];
  const activeScope = scopes.find((s) => s.key === activeHalf)
    ?? scopes.find((s) => s.key === "full") ?? scopes[0];

  // 群組順序完全依 page.tsx 傳入；賽季佔位（value=SEASON_GROUP）由本元件掛上半季子頁籤與內容。
  const tabGroups: HierarchicalTabGroup<string, string>[] = groups.map((g) => ({
    value: g.value,
    label: g.label,
    items: g.value === SEASON_GROUP ? seasonItems : ([] as { value: string; label: string }[]),
  }));
  const contentFor = Object.fromEntries(groups.map((g) => [g.value, g.content]));
  const isHalf = activeHalf !== "full";
  const onSeason = activeGroup === SEASON_GROUP;
  // 只有半季子頁籤存在時面板才是 tabpanel；其餘群組的父層只是狀態切換（aria-pressed）。
  const panelLabel = onSeason && seasonItems.length > 0
    ? `${groups.find((g) => g.value === SEASON_GROUP)?.label ?? "賽季"}・${HALF_LABEL[activeHalf]}`
    : undefined;

  return (
    <div>
      <StickyNavBar label="球隊資料導覽" flush>
        <HierarchicalTabs
          label="球隊資料範圍"
          groups={tabGroups}
          activeGroup={activeGroup}
          activeItem={activeHalf}
          onGroupChange={setActiveGroup}
          onItemChange={(v) => setActiveHalf(v as ScopeKey)}
          controls={onSeason && years.length > 1
            ? <YearSelect years={years} value={year} currentYear={currentYear} basePath={`/teams/${code}`} />
            : undefined}
        />
      </StickyNavBar>

      <TabPanel label={panelLabel}>
      {onSeason ? (
        <div className="space-y-5">
          {scopesUnavailable && <SourceUnavailable label="攻守概覽" />}
          {activeScope && (
            <TeamScopeOverview teamCode={code} scope={activeScope} teamN={teamN} der={der} half={activeHalf}
              derUnavailable={derUnavailable} />
          )}
          {isHalf && (
            <p className="-mt-3 text-[11px] text-faint">
              主力選手／對戰各隊／戰績分項為全年（官方個人與特殊戰績無上下半季）。
            </p>
          )}
          {seasonSupporting}
        </div>
      ) : (
        contentFor[activeGroup]
      )}
      </TabPanel>
    </div>
  );
}
