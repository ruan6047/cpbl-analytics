"use client";

// 球員頁「分項與對戰」的投打對決區（UX-MATCHUP2）。
// 只整合共用 MatchupExplorer：主角固定為當前球員（無主角選擇器），查詢狀態
// 收在本區 local state，但資料範圍由球員頁全域 scope 同步；
// 「在投打對決頁開啟」以 matchupsHref 帶當前查詢回 /matchups 跨球員入口。
// EB 判斷、fail-closed 與空／錯誤狀態全在共用面板內，本檔不得另造。
import Link from "next/link";
import { useEffect, useState } from "react";
import {
  DEFAULT_CONTROLS,
  matchupsHref,
  type ControlsPatch,
  type MatchupControls,
} from "@/components/matchups/controls";
import MatchupExplorer from "@/components/matchups/explorer";
import type { Role } from "@/components/matchups/api";
import type { PlayerScope } from "./layers";

export function PlayerMatchupsSection({ id, role, name, scope, switches, onQuery }: {
  id: string;
  role: Role;
  name: string | null;
  scope: PlayerScope;
  /** 換季次數（SeasonCheck）；變了就重抓，保留使用者選的條件。 */
  switches: number;
  /** 使用者改了查詢條件：本區的請求由 API 決定本季，讓頁面同時重新確認年份。 */
  onQuery: () => void;
}) {
  const [controls, setControls] = useState<MatchupControls>({
    ...DEFAULT_CONTROLS,
    scope,
  });
  useEffect(() => setControls((c) => ({ ...c, scope })), [scope]);
  const patch = (p: ControlsPatch) => {
    setControls((c) => ({ ...c, ...p }));
    onQuery();
  };

  return (
    <section className="mb-6">
      <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="text-lg font-bold tracking-[0.04em] text-ink">投打對決</h2>
        <span className="text-xs text-muted">
          對特定球隊／{role === "batting" ? "投手" : "打者"}的歷史對戰紀錄——描述性統計，非未來預測。
        </span>
        <Link
          href={matchupsHref(id, role, controls)}
          className="ml-auto text-sm text-accent hover:underline"
        >
          在投打對決頁開啟 →
        </Link>
      </div>
      <MatchupExplorer
        key={switches}
        pid={id}
        role={role}
        subjectName={name}
        controls={controls}
        onPatch={patch}
        compactInsight
        hideScopeControl
      />
    </section>
  );
}
